package expr

import (
	"strings"
	"testing"
)

func FuzzFrontend(f *testing.F) {
	for _, seed := range []string{
		`-9223372036854775808`, `9223372036854775808`, `1e+`, `length("a\"b")`, `"\q"`,
		`year("2024-02-29 12:34:56") == 2024`, `(1 ? "yes" : p.x) == "yes"`, `0 and (1 ? p.x : 1)`,
	} {
		f.Add(seed)
	}
	f.Fuzz(func(t *testing.T, source string) {
		if len(source) > 1024 {
			t.Skip()
		}
		plan, err := InspectPlan(source)
		if err != nil {
			if plan != "" {
				t.Fatalf("failed inspection produced plan %q", plan)
			}
			return
		}
		if !strings.Contains(plan, "entry int64 <- %") {
			t.Fatalf("valid plan has no entry: %q", plan)
		}
	})
}
