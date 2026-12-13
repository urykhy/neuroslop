package expr

import (
	"math"
	"testing"
)

func TestParseIntegerBounds(t *testing.T) {
	for source, want := range map[string]int64{"-9223372036854775808": math.MinInt64, "9223372036854775807": math.MaxInt64} {
		got, err := parse(source)
		if err != nil || got != (integerLiteral{value: want}) {
			t.Errorf("parse(%q) = %v, %v; want %d", source, got, err, want)
		}
	}
}

func TestParseRejectsInvalidIntegers(t *testing.T) {
	for _, source := range []string{"9223372036854775808", "-9223372036854775809", "1 2", "", "-"} {
		if _, err := parse(source); err == nil {
			t.Errorf("parse(%q) unexpectedly succeeded", source)
		}
	}
}
