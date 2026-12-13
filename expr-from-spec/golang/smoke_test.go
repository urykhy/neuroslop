package expr_test

import (
	"testing"

	"example.com/expr"
)

func TestUserParamsPreservesExactInteger(t *testing.T) {
	const beyondFloatPrecision int64 = 9007199254740993
	params := expr.UserParams{"p": map[string]any{"value": beyondFloatPrecision}}
	got, ok := params["p"].(map[string]any)["value"].(int64)
	if !ok || got != beyondFloatPrecision {
		t.Fatalf("value = %d (int64: %t), want %d as int64", got, ok, beyondFloatPrecision)
	}
}
