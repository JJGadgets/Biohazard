package validation

import (
	"cmp"
	"testing"
)

func ownership(i inventory, f findings) {
	type target struct{ group, kind, namespace, name string }
	owners := map[target]string{}
	for _, r := range i.objects() {
		m := r.object
		ns := str(m, "metadata.namespace")
		switch group(str(m, "apiVersion")) + "/" + str(m, "kind") {
		case "inference.llmkube.dev/ModelPool":
			for _, member := range items(m, "spec.members") {
				owners[target{"inference.llmkube.dev", "InferenceService", ns, str(member, "inferenceServiceRef.name")}] = r.id()
			}
		case "autoscaling/HorizontalPodAutoscaler", "keda.sh/ScaledObject":
			ref, _ := field(m, "spec.scaleTargetRef").(object)
			owners[target{group(cmp.Or(str(ref, "apiVersion"), "apps/v1")), cmp.Or(str(ref, "kind"), "Deployment"), ns, str(ref, "name")}] = r.id()
		}
	}
	for _, r := range i.objects() {
		m := r.object
		key := target{group(str(m, "apiVersion")), str(m, "kind"), str(m, "metadata.namespace"), str(m, "metadata.name")}
		if owner, ok := owners[key]; ok && field(m, "spec.replicas") != nil {
			f.add(r, "spec.replicas conflicts with %s", owner)
		}
	}
}

func TestReplicaOwner(t *testing.T) {
	i := inventory{rendered: decode(t, "workload", []byte(`
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: {namespace: app, name: scaler}
spec: {scaleTargetRef: {name: web}}
---
apiVersion: apps/v1
kind: Deployment
metadata: {namespace: app, name: web}
spec: {replicas: 0}
---
apiVersion: apps/v1
kind: Deployment
metadata: {namespace: other, name: web}
spec: {replicas: 1}
`))}
	f := findings{}
	ownership(i, f)
	if len(f) != 1 {
		t.Fatal(f)
	}
}
