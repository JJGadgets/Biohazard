package validation

import (
	"cmp"
	"path/filepath"
	"testing"
)

func granted(resources []resource, from object, ns string, ref object) bool {
	dest := str(ref, "namespace")
	if dest == "" || dest == ns {
		return true
	}
	for _, r := range resources {
		g := r.object
		if group(str(g, "apiVersion")) != "gateway.networking.k8s.io" || str(g, "kind") != "ReferenceGrant" || str(g, "metadata.namespace") != dest {
			continue
		}
		for _, src := range items(g, "spec.from") {
			if str(src, "namespace") != ns || str(src, "kind") != str(from, "kind") || str(src, "group") != group(str(from, "apiVersion")) {
				continue
			}
			for _, to := range items(g, "spec.to") {
				name := str(to, "name")
				if str(to, "group") == str(ref, "group") && str(to, "kind") == cmp.Or(str(ref, "kind"), "Service") && (name == "" || name == str(ref, "name")) {
					return true
				}
			}
		}
	}
	return false
}

func gateway(i inventory, f findings) {
	resources := i.objects()
	check := func(r resource, ns string) {
		visit(r.object["spec"], func(m object) {
			for _, ref := range items(m, "backendRefs") {
				if !granted(resources, r.object, ns, ref) {
					f.add(r, "no ReferenceGrant from %s to %s %s/%s", ns, cmp.Or(str(ref, "kind"), "Service"), str(ref, "namespace"), str(ref, "name"))
				}
			}
		})
	}
	const auth = "kube/deploy/core/ingress/envoy-gateway/forward-auth"
	for _, r := range resources {
		switch str(r.object, "kind") {
		case "HTTPRoute", "GRPCRoute", "SecurityPolicy":
			if ns := str(r.object, "metadata.namespace"); ns != "" {
				check(r, ns)
			}
		case "Kustomization":
			if i.rendered != nil {
				continue
			}
			components, _ := field(r.object, "spec.components").([]any)
			for _, c := range components {
				if path, ok := c.(string); ok && filepath.Join(r.template(), path) == auth {
					for _, policy := range resources {
						if policy.file == auth+"/securitypolicy.yaml" {
							policy.file = r.file + " " + r.id()
							check(policy, str(r.object, "spec.targetNamespace"))
						}
					}
				}
			}
		}
	}
}

func TestReferenceGrant(t *testing.T) {
	rs := decode(t, "grant", []byte(`
apiVersion: gateway.networking.k8s.io/v1beta1
kind: ReferenceGrant
metadata: {namespace: authentik}
spec:
  from: [{group: gateway.envoyproxy.io, kind: SecurityPolicy, namespace: ai}]
  to: [{group: "", kind: Service, name: authentik}]
`))
	from := object{"kind": "SecurityPolicy", "apiVersion": "gateway.envoyproxy.io/v1alpha1"}
	ref := object{"namespace": "authentik", "name": "authentik"}
	if !granted(rs, from, "ai", ref) || granted(rs, from, "other", ref) {
		t.Fatal("incorrect source namespace match")
	}
	ref["name"] = "other"
	if granted(rs, from, "ai", ref) || !granted(nil, from, "authentik", ref) {
		t.Fatal("incorrect target match")
	}
}
