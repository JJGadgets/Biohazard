package validation

import (
	"fmt"
	"reflect"
	"testing"
)

func storage(i inventory) map[string]object {
	result := map[string]object{}
	for _, r := range i.objects() {
		m := r.object
		id := r.id()
		if i.rendered == nil {
			id = r.file + " " + id
		}
		state := object{}
		switch str(m, "kind") {
		case "Kustomization":
			if r.template() != volsync || i.rendered != nil {
				continue
			}
			for _, k := range []string{"PVC", "SC", "ACCESSMODE", "VOLUMEMODE"} {
				state[k] = r.sub(k)
			}
			state["namespace"] = str(m, "spec.targetNamespace")
			state["prune"] = field(m, "spec.prune")
			state["deletionPolicy"] = field(m, "spec.deletionPolicy")
		case "PersistentVolumeClaim", "PersistentVolume", "StatefulSet", "StorageClass":
			for _, key := range []string{
				"spec.storageClassName", "spec.volumeMode", "spec.accessModes", "spec.volumeName",
				"spec.persistentVolumeReclaimPolicy", "spec.persistentVolumeClaimRetentionPolicy", "reclaimPolicy",
			} {
				state[key] = field(m, key)
			}
			for _, k := range []string{"labels", "annotations"} {
				meta, _ := field(m, "metadata."+k).(object)
				state[k] = meta["kustomize.toolkit.fluxcd.io/prune"]
			}
			for _, claim := range items(m, "spec.volumeClaimTemplates") {
				state["claim "+str(claim, "metadata.name")] = []any{
					field(claim, "spec.storageClassName"), field(claim, "spec.accessModes"), field(claim, "spec.volumeMode"),
				}
			}
		default:
			continue
		}
		result[id] = state
	}
	return result
}

func storageChanges(before, after inventory, f findings) {
	current := storage(after)
	for id, old := range storage(before) {
		next, ok := current[id]
		if !ok {
			f[id+": removed or renamed storage resource"] = true
			continue
		}
		for k, v := range old {
			if !reflect.DeepEqual(v, next[k]) {
				f[fmt.Sprintf("%s: changed storage field %s", id, k)] = true
			}
		}
	}
}

func TestClaimLifecycle(t *testing.T) {
	claim := func(name, sc, size, prune string) inventory {
		return inventory{rendered: decode(t, "claim", fmt.Appendf(nil, `
kind: PersistentVolumeClaim
metadata: {name: %s, namespace: app, labels: {kustomize.toolkit.fluxcd.io/prune: %s}}
spec: {storageClassName: %s, resources: {requests: {storage: %s}}}
`, name, prune, sc, size))}
	}
	base := claim("data", "file", "5Gi", "Disabled")
	for _, tc := range []struct {
		next     inventory
		problems int
	}{
		{claim("data", "file", "10Gi", "Disabled"), 0},
		{claim("other", "file", "5Gi", "Disabled"), 1},
		{claim("data", "block", "5Gi", "Enabled"), 2},
	} {
		f := findings{}
		storageChanges(base, tc.next, f)
		if len(f) != tc.problems {
			t.Fatal(f)
		}
	}
}
