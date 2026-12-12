package validation

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"io"
	"io/fs"
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"

	"go.yaml.in/yaml/v3"
)

const (
	cluster = "kube/deploy/core/db/pg/clusters/template"
	pguser  = cluster + "/pguser"
	volsync = "kube/deploy/core/storage/volsync/template"
)

type object = map[string]any

func field(m object, path string) any {
	var v any = m
	for key := range strings.SplitSeq(path, ".") {
		parent, _ := v.(object)
		v = parent[key]
	}
	return v
}

func str(m object, path string) string {
	s, _ := field(m, path).(string)
	return s
}

func items(m object, path string) []object {
	var result []object
	list, _ := field(m, path).([]any)
	for _, v := range list {
		if o, ok := v.(object); ok {
			result = append(result, o)
		}
	}
	return result
}

func group(api string) string {
	g, _, ok := strings.Cut(api, "/")
	if !ok {
		return ""
	}
	return g
}

type resource struct {
	object
	file string
}

func (r resource) id() string {
	return fmt.Sprintf("%s %s/%s", str(r.object, "kind"), str(r.object, "metadata.namespace"), str(r.object, "metadata.name"))
}

func decode(t *testing.T, file string, data []byte) []resource {
	t.Helper()
	var result []resource
	d := yaml.NewDecoder(bytes.NewReader(data))
	for {
		var m object
		err := d.Decode(&m)
		if err == io.EOF {
			return result
		}
		if err != nil {
			t.Fatalf("cannot decode %s document %d", file, len(result)+1)
		}
		if m != nil {
			result = append(result, resource{m, file})
		}
	}
}

type inventory struct {
	root      string
	source    []resource
	rendered  []resource
	templates map[string][]resource
}

func load(t *testing.T, root string) inventory {
	t.Helper()
	i := inventory{root: root, templates: map[string][]resource{}}
	dir, err := os.OpenRoot(root)
	if err != nil {
		t.Fatal(err)
	}
	defer dir.Close()
	err = fs.WalkDir(dir.FS(), "kube/deploy", func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() || !strings.HasSuffix(path, ".yaml") || strings.Contains(path, ".sops.") {
			return nil
		}
		data, err := dir.ReadFile(path)
		if err != nil {
			return err
		}
		if !bytes.Contains(data, []byte("apiVersion:")) {
			return nil
		}
		i.source = append(i.source, decode(t, path, data)...)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{cluster, pguser, volsync} {
		cmd := exec.Command("kustomize", "build", filepath.Join(root, path))
		data, err := cmd.Output()
		if err != nil {
			t.Fatalf("kustomize build %s: %v", path, err)
		}
		i.templates[path] = decode(t, path, data)
		if len(i.templates[path]) == 0 {
			t.Fatalf("empty template %s", path)
		}
	}
	return i
}

type findings map[string]bool

func (f findings) add(r resource, format string, args ...any) {
	f[r.file+" "+r.id()+": "+fmt.Sprintf(format, args...)] = true
}

func (r resource) template() string { return filepath.Clean(str(r.object, "spec.path")) }

func matches(target, m object) bool {
	api := str(m, "apiVersion")
	fields := map[string]string{
		"group":   group(api),
		"version": api[strings.LastIndex(api, "/")+1:],
		"kind":    str(m, "kind"),
		"name":    str(m, "metadata.name"),
	}
	for k, value := range fields {
		if pattern := str(target, k); pattern != "" {
			if ok, _ := regexp.MatchString("^(?:"+pattern+")$", value); !ok {
				return false
			}
		}
	}
	return true
}

func patches(i inventory, f findings) {
	for _, ks := range i.source {
		resources, ok := i.templates[ks.template()]
		if !ok {
			continue
		}
		for _, p := range items(ks.object, "spec.patches") {
			target, ok := p["target"].(object)
			if !ok {
				continue
			}
			found := false
			for _, r := range resources {
				if matches(target, r.object) {
					found = true
					break
				}
			}
			if !found {
				sum := sha256.Sum256(fmt.Append(nil, p))
				f.add(ks, "no match for %v in %s for patch %x", target, ks.template(), sum[:6])
			}
		}
	}
}

func check(t *testing.T, i inventory) findings {
	f := findings{}
	patches(i, f)
	databases(i, f)
	backups(i, f)
	gateway(i, f)
	ownership(i, f)
	links(t, i.root, f)
	return f
}

func TestRepository(t *testing.T) {
	base := os.Getenv("BASE_DIR")
	if base == "" {
		t.Skip("set BASE_DIR to a clean checkout of the PR base")
	}
	before, after := load(t, base), load(t, "..")
	if a, b := os.Getenv("BASE_RENDER"), os.Getenv("HEAD_RENDER"); a != "" || b != "" {
		before.rendered = render(t, a)
		after.rendered = render(t, b)
	}
	known := check(t, before)
	current := check(t, after)
	triggerRemovals(before, after, current)
	storageChanges(before, after, current)
	for _, issue := range slices.Sorted(maps.Keys(current)) {
		if !known[issue] {
			t.Error(issue)
		} else {
			t.Log("existing:", issue)
		}
	}
}

func TestPatchTarget(t *testing.T) {
	if matches(object{"name": "wrong"}, object{"metadata": object{"name": "home"}}) {
		t.Fatal("accepted the wrong patch name")
	}
	i := inventory{templates: map[string][]resource{cluster: {{object: object{"apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster"}}}}}
	i.source = decode(t, "home", []byte(`
kind: Kustomization
spec:
  path: ./kube/deploy/core/db/pg/clusters/template
  patches:
  - target: {group: postgresql.cnpg.io, kind: Cluster}
  - target: {group: postgres-operator.crunchydata.com, kind: PostgresCluster}
    patch: initial
`))
	f := findings{}
	patches(i, f)
	if len(f) != 1 {
		t.Fatal(f)
	}
	items(i.source[0].object, "spec.patches")[1]["patch"] = "add user"
	patches(i, f)
	if len(f) != 2 {
		t.Fatal("edit to a stale patch was hidden")
	}
}

func render(t *testing.T, path string) []resource {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	rs := decode(t, "render", data)
	if !slices.ContainsFunc(rs, func(r resource) bool { return r.template() == cluster }) {
		t.Fatal("expected flate build ks output including the Postgres Kustomization")
	}
	return rs
}

func (i inventory) objects() []resource {
	if i.rendered != nil {
		return i.rendered
	}
	return i.source
}

func (r resource) sub(key string) string { return str(r.object, "spec.postBuild.substitute."+key) }

func visit(v any, fn func(object)) {
	switch m := v.(type) {
	case object:
		fn(m)
		for _, child := range m {
			visit(child, fn)
		}
	case []any:
		for _, child := range m {
			visit(child, fn)
		}
	}
}
