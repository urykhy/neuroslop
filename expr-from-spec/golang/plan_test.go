package expr

import (
	"strings"
	"testing"
)

func TestInspectPlanValidatesWithoutEvaluating(t *testing.T) {
	plan, err := InspectPlan(`length(p.unbound) > 3`)
	if err != nil || !strings.Contains(plan, `string param "p.unbound"`) || !strings.Contains(plan, "operation slot 0") ||
		!strings.Contains(plan, "entry int64 <-") {
		t.Fatalf("InspectPlan = %q, %v; want typed parameter, cache slot and entry", plan, err)
	}
	if plan, err := InspectPlan(`length(1)`); plan != "" || err == nil {
		t.Fatalf("invalid InspectPlan = %q, %v; want only error", plan, err)
	}
}
