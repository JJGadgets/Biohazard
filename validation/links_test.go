package validation

import (
	"io/fs"
	"net/url"
	"os"
	"path"
	"regexp"
	"strings"
	"testing"
)

var link = regexp.MustCompile(`\[[^\]\n]*\]\(([^)\s]+)\)`)

func links(t *testing.T, root string, f findings) {
	t.Helper()
	dir, err := os.OpenRoot(root)
	if err != nil {
		t.Fatal(err)
	}
	defer dir.Close()
	check := func(file string) {
		data, err := dir.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		for _, match := range link.FindAllSubmatch(data, -1) {
			u, err := url.Parse(string(match[1]))
			if err != nil {
				f[file+": invalid link"] = true
				continue
			}
			if u.IsAbs() || u.Host != "" || u.Path == "" {
				continue
			}
			target := path.Join(path.Dir(file), u.Path)
			if strings.HasPrefix(u.Path, "/") {
				target = strings.TrimPrefix(u.Path, "/")
			}
			if _, err := dir.Stat(target); err != nil {
				f[file+": missing link target "+target] = true
			}
		}
	}
	check("AGENTS.md")
	err = fs.WalkDir(dir.FS(), ".agents", func(file string, d fs.DirEntry, err error) error {
		if err == nil && !d.IsDir() && path.Ext(file) == ".md" {
			check(file)
		}
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestInstructionLinks(t *testing.T) {
	root := t.TempDir()
	if err := os.Mkdir(root+"/.agents", 0700); err != nil {
		t.Fatal(err)
	}
	for name, body := range map[string]string{
		"AGENTS.md":        "[guide](.agents/guide.md#one) [site](https://example.com)",
		".agents/guide.md": "[root](../AGENTS.md) [missing](moved.md)",
	} {
		if err := os.WriteFile(root+"/"+name, []byte(body), 0600); err != nil {
			t.Fatal(err)
		}
	}
	f := findings{}
	links(t, root, f)
	if len(f) != 1 || !f[".agents/guide.md: missing link target .agents/moved.md"] {
		t.Fatal(f)
	}
}
