package validation

import (
	"strings"
	"testing"
)

func databases(i inventory, f findings) {
	provided := map[string]bool{}
	for _, ks := range i.source {
		if ks.template() != pguser {
			continue
		}
		ns, user, app := str(ks.object, "spec.targetNamespace"), ks.sub("PG_DB_USER"), ks.sub("PG_APP_NS")
		pg := "pg-" + ks.sub("PG_NAME")
		secret := pg + "-pguser-" + user + "-cnpg"
		if ns == "" || user == "" || app == "" || pg == "pg-" {
			f.add(ks, "incomplete pguser substitutions")
			continue
		}
		provided[app+"/"+secret] = true
		need := map[string]bool{"Cluster": true, "Database": true, "DatabaseRole": true, "ExternalSecret": true, "SecretStore": true, "PushSecret": true}
		resources := i.rendered
		if resources == nil {
			resources = append(resources, i.templates[pguser]...)
			for _, c := range i.source {
				if c.template() == cluster && c.sub("PG_APP_NS") == ns && c.sub("PG_APP_NAME") == ks.sub("PG_NAME") {
					resources = append(resources, i.templates[cluster]...)
				}
			}
		}
		replace := strings.NewReplacer("${PG_NAME}", ks.sub("PG_NAME"), "${PG_APP_NAME}", ks.sub("PG_NAME"), "${PG_DB_USER}", user, "${PG_APP_NS}", app)
		for _, r := range resources {
			m := r.object
			get := func(key string) string {
				v := str(m, key)
				if i.rendered == nil {
					return replace.Replace(v)
				}
				return v
			}
			if i.rendered != nil && get("metadata.namespace") != ns {
				continue
			}
			kind := get("kind")
			if group(get("apiVersion")) == "postgresql.cnpg.io" {
				if kind == "Cluster" && get("metadata.name") == pg {
					delete(need, kind)
				}
				if get("spec.cluster.name") != pg || get("spec.name") != user || get("spec.ensure") == "absent" {
					continue
				}
				owned := kind == "Database" && get("spec.owner") == user
				login := kind == "DatabaseRole" && get("spec.passwordSecret.name") == secret && field(m, "spec.login") == true
				if owned || login {
					delete(need, kind)
				}
			}
			if group(get("apiVersion")) != "external-secrets.io" {
				continue
			}
			store := pg + "-" + app + "-" + user
			switch kind {
			case "ExternalSecret":
				if get("spec.target.name") == secret && get("spec.target.template.data.username") == user && get("spec.target.template.data.password") != "" {
					delete(need, kind)
				}
			case "SecretStore":
				if get("metadata.name") == store && get("spec.provider.kubernetes.remoteNamespace") == app {
					delete(need, kind)
				}
			case "PushSecret":
				if get("spec.selector.secret.name") != secret {
					continue
				}
				keys := map[string]bool{}
				for _, d := range items(m, "spec.data") {
					k := str(d, "match.secretKey")
					if replace.Replace(str(d, "match.remoteRef.remoteKey")) == secret && str(d, "match.remoteRef.property") == k {
						keys[k] = true
					}
				}
				for _, ref := range items(m, "spec.secretStoreRefs") {
					if replace.Replace(str(ref, "name")) == store && keys["username"] && keys["password"] {
						delete(need, kind)
					}
				}
			}
		}
		for kind := range need {
			f.add(ks, "missing or inconsistent %s for %s/%s in %s", kind, pg, user, ns)
		}
	}
	for _, r := range i.objects() {
		if str(r.object, "kind") != "HelmRelease" {
			continue
		}
		ns := str(r.object, "spec.targetNamespace")
		if ns == "" {
			ns = str(r.object, "metadata.namespace")
		}
		visit(field(r.object, "spec.values"), func(m object) {
			name := str(m, "secretKeyRef.name")
			if strings.Contains(name, "-pguser-") && strings.HasSuffix(name, "-cnpg") && !provided[ns+"/"+name] {
				f.add(r, "no pguser produces %s/%s", ns, name)
			}
		})
	}
}

func TestMissingRole(t *testing.T) {
	i := inventory{source: decode(t, "app", []byte(`
spec:
  path: ./kube/deploy/core/db/pg/clusters/template/pguser
  targetNamespace: pg
  postBuild:
    substitute: {PG_NAME: home, PG_DB_USER: immich, PG_APP_NS: immich}
`))}
	i.rendered = decode(t, "render", []byte(`
apiVersion: postgresql.cnpg.io/v1
kind: DatabaseRole
metadata: {namespace: pg}
spec: {login: true, name: immich, cluster: {name: pg-home}, passwordSecret: {name: pg-home-pguser-immich-cnpg}}
`))
	for _, ns := range []string{"pg", "other"} {
		i.rendered[0].object["metadata"] = object{"namespace": ns}
		f := findings{}
		databases(i, f)
		missing := false
		for issue := range f {
			missing = missing || strings.Contains(issue, "DatabaseRole")
		}
		if missing != (ns != "pg") {
			t.Fatal(f)
		}
	}
}
