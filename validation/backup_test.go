package validation

import (
	"path/filepath"
	"strings"
	"testing"
)

func imageKey(ref string) string {
	if strings.Contains(ref, "@sha256:") {
		return filepath.Base(ref)
	}
	return ref
}

func triggerRemovals(before, after inventory, f findings) {
	for _, old := range before.source {
		for _, key := range []string{"VS_APP_CURRENT_VERSION", "PG_APP_CURRENT_VERSION"} {
			if old.sub(key) == "" || !strings.HasPrefix(old.file, "kube/deploy/apps/") {
				continue
			}
			for _, ks := range after.source {
				if ks.id() == old.id() && ks.sub(key) == "" {
					f.add(ks, "removed %s", key)
				}
			}
		}
	}
}

func backups(i inventory, f findings) {
	versions := map[string]map[string]bool{}
	for _, r := range i.source {
		dir := filepath.Dir(r.file)
		if filepath.Base(dir) != "app" {
			continue
		}
		app := filepath.Dir(dir)
		if versions[app] == nil {
			versions[app] = map[string]bool{}
		}
		switch str(r.object, "kind") {
		case "HelmRelease":
			visit(field(r.object, "spec.values"), func(m object) {
				if repo := str(m, "repository"); repo != "" {
					versions[app][imageKey(repo+":"+str(m, "tag"))] = true
				}
			})
		case "OCIRepository":
			versions[app][str(r.object, "spec.url")+":"+str(r.object, "spec.ref.tag")] = true
		}
	}
	for _, ks := range i.source {
		if !strings.HasPrefix(ks.file, "kube/deploy/apps/") {
			continue
		}
		for _, key := range []string{"VS_APP_CURRENT_VERSION", "PG_APP_CURRENT_VERSION"} {
			want := ks.sub(key)
			if want == "" {
				continue
			}
			v := versions[filepath.Dir(ks.file)]
			tag, _, _ := strings.Cut(want, "@")
			if !v[imageKey(want)] && !v["oci://"+tag] {
				f.add(ks, "%s does not match an app image or chart tag", key)
			}
			if key != "VS_APP_CURRENT_VERSION" || ks.template() != volsync {
				continue
			}
			rs := i.rendered
			name := ks.sub("PVC") + "-r2-updates-restic"
			if rs == nil {
				rs = i.templates[volsync]
				name = "${PVC}-r2-updates-restic"
				want = "${VS_APP_CURRENT_VERSION:=manual}"
			}
			found := false
			for _, r := range rs {
				if i.rendered != nil && str(r.object, "metadata.namespace") != str(ks.object, "spec.targetNamespace") {
					continue
				}
				if str(r.object, "kind") == "ReplicationSource" && str(r.object, "metadata.name") == name && str(r.object, "spec.trigger.manual") == want {
					found = true
					break
				}
			}
			if !found {
				f.add(ks, "missing matching manual trigger on %s", name)
			}
		}
	}
}

func TestImageDigestChange(t *testing.T) {
	i := inventory{source: decode(t, "kube/deploy/apps/test/ks.yaml", []byte(`
spec:
  postBuild:
    substitute: {VS_APP_CURRENT_VERSION: "repo:v1@sha256:old"}
`))}
	hr := decode(t, "kube/deploy/apps/test/app/hr.yaml", []byte(`
kind: HelmRelease
spec:
  values:
    image: {repository: repo, tag: "v1@sha256:old"}
`))[0]
	i.source = append(i.source, hr)
	f := findings{}
	backups(i, f)
	if len(f) != 0 {
		t.Fatal(f)
	}
	field(hr.object, "spec.values.image").(object)["tag"] = "v1@sha256:new"
	backups(i, f)
	if len(f) != 1 {
		t.Fatal("missed stale backup trigger")
	}
}
