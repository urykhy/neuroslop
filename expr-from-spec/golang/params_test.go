package expr

import (
	"math"
	"strings"
	"testing"
)

func TestIntegerReadConversions(t *testing.T) {
	p, err := compile("p.a.b")
	if err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		value any
		want  int64
	}{{int64(9007199254740993), 9007199254740993}, {true, 1}, {false, 0}, {-1.9, -1}, {-0x1p63, math.MinInt64}} {
		context := &EvaluationContext{params: UserParams{"p": map[string]any{"a.b": test.value}}}
		if got := p.entry(context); got != test.want || context.diagnostic != "" {
			t.Errorf("read %v = %d (%q); want %d", test.value, got, context.diagnostic, test.want)
		}
	}
}

func TestIntegerReadRejectsInvalidInputs(t *testing.T) {
	for _, params := range []UserParams{
		nil, {"p": 1}, {"p": map[string]any{}}, {"p": map[string]any{"n": nil}},
		{"p": map[string]any{"n": "42"}}, {"p": map[string]any{"n": 0x1p63}}, {"p": map[string]any{"n": math.NaN()}},
	} {
		context := &EvaluationContext{params: params}
		if got := newParamRead("p.n").integer(context); got != 0 || !strings.Contains(context.diagnostic, "p.n") {
			t.Errorf("read with %v = %d, %q; want failure identifying p.n", params, got, context.diagnostic)
		}
	}
}
