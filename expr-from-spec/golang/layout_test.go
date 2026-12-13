package expr

import "testing"

func TestTypedLayoutSharesSlotsAcrossRules(t *testing.T) {
	var c compiler
	for _, source := range []string{`p.x`, `p.x == 1`, `double(p.x)`, `p.x > 0.5`, `p.x == "yes"`, `length(p.y) > 1`} {
		if _, err := c.compile(source); err != nil {
			t.Fatal(err)
		}
	}
	if got := c.layout.sizes(); got != [kindCount]int{1, 1, 2} {
		t.Fatalf("sizes = %v; want [1 1 2]", got)
	}
	if i := c.layout.intern("p.x", stringKind); i != 0 || c.layout.intern("p.y", stringKind) != 1 {
		t.Fatal("existing string slots were not reused")
	}
}
