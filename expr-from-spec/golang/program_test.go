package expr

import (
	"math"
	"strings"
	"testing"
)

func checkResults(t *testing.T, tests map[string]int64) {
	t.Helper()
	for source, want := range tests {
		p, err := compile(source)
		if err != nil {
			t.Errorf("compile(%q): %v", source, err)
			continue
		}
		context := new(EvaluationContext)
		if got := p.entry(context); got != want || context.diagnostic != "" {
			t.Errorf("evaluate(%q) = %d, %q; want %d", source, got, context.diagnostic, want)
		}
	}
}

func TestCheckedArithmetic(t *testing.T) {
	checkResults(t, map[string]int64{"7 - 2 - 1": 4, "1 + -2": -1, "-9223372036854775808 - -9223372036854775808": 0})
	for source, diagnostic := range map[string]string{
		"9223372036854775807 + 1": "addition overflow", "-9223372036854775808 - 1": "subtraction overflow",
		"p.first + q.second": "p.first",
	} {
		c, err := NewCalculator(map[string]string{"a": source})
		if err != nil {
			t.Fatal(err)
		}
		if _, err := c.Process(nil); err == nil || !strings.Contains(err.Error(), diagnostic) {
			t.Errorf("evaluate(%q) error = %v; want %q", source, err, diagnostic)
		}
	}
}

func TestIntegerComparisons(t *testing.T) {
	checkResults(t, map[string]int64{
		"1 + 2 == 3": 1, "9007199254740993 ≠ 9007199254740992": 1, "1 < 2 == 1": 1,
		"1 <= 1": 1, "2 > 3": 0, "3 >= 3": 1, "1 != 1": 0,
	})
}

func TestNegationGroupingAndPrecedence(t *testing.T) {
	checkResults(t, map[string]int64{"not 2 == 1": 1, "(not 2) == 1": 0, "!!7": 1, "(1 + 2) - 3": 0})
	for _, source := range []string{"(1", "1)", "1 == not 0"} {
		if _, err := compile(source); err == nil {
			t.Errorf("compile(%q) unexpectedly succeeded", source)
		}
	}
}

func TestLogicalShortCircuitAndPrecedence(t *testing.T) {
	checkResults(t, map[string]int64{
		"0 and p.missing": 0, "1 or p.missing": 1, "1 or 0 and 0": 1, "(1 or 0) and 0": 0,
		"0 && p.missing || 7": 1, "not 0 && 2": 1,
	})
	c, err := NewCalculator(map[string]string{"a": "1 and p.missing"})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := c.Process(nil); err == nil || !strings.Contains(err.Error(), "p.missing") {
		t.Fatalf("Process error = %v; want reached missing parameter", err)
	}
}

func TestIntegerConditional(t *testing.T) {
	checkResults(t, map[string]int64{
		"1 ? 0 : 1 ? 2 : 3": 0, "1 ? 7 : p.missing": 7, "0 ? p.missing : 6": 6,
		"0 or 1 ? 2 : 3": 2, "1 ? 0 ? 2 : 3 : 4": 3,
	})
	p, err := compile("0 ? 7 : p.missing")
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	p.entry(context)
	if !strings.Contains(context.diagnostic, "p.missing") {
		t.Fatalf("diagnostic = %q; want reached missing parameter", context.diagnostic)
	}
}

func TestDoubleLiteralAndFinalConversion(t *testing.T) {
	checkResults(t, map[string]int64{"-1.9": -1, "1e-3": 0, "-9223372036854775808.0": math.MinInt64, ".5": 0, "1.": 1, "1.2E+3": 1200})
	for _, source := range []string{"1e+", "1e999"} {
		if _, err := compile(source); err == nil {
			t.Errorf("compile(%q) unexpectedly succeeded", source)
		}
	}
	c, err := NewCalculator(map[string]string{"a": "9223372036854775808.0"})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := c.Process(nil); err == nil || !strings.Contains(err.Error(), "out of int64 range") {
		t.Fatalf("Process error = %v; want conversion failure", err)
	}
}

func TestMixedNumericOperations(t *testing.T) {
	checkResults(t, map[string]int64{
		"9007199254740993 == 9007199254740992.0": 1, "1 ? 2 : 3.5": 2, "!0.5": 0,
	})
	for _, source := range []string{"p.x == 1", "p.x > 1.5", "double(p.x) > 1", "(1 ? p.x : 0.0) > 1.5"} {
		p, err := compile(source)
		if err != nil {
			t.Fatal(err)
		}
		context := &EvaluationContext{params: UserParams{"p": map[string]any{"x": 1.75}}}
		if got := p.entry(context); got != 1 || context.diagnostic != "" {
			t.Errorf("evaluate(%q) = %d, %q; want 1", source, got, context.diagnostic)
		}
	}
	for _, source := range []string{"double(p.x)", "1e308 + 1e308"} {
		c, err := NewCalculator(map[string]string{"a": source})
		if err != nil {
			t.Fatal(err)
		}
		if _, err := c.Process(UserParams{"p": map[string]any{"x": math.Inf(1)}}); err == nil {
			t.Errorf("evaluate(%q) unexpectedly succeeded", source)
		}
	}
}

func TestStringLiteralsComparisonsAndTruth(t *testing.T) {
	checkResults(t, map[string]int64{`"a" < "b"`: 1, `!""`: 0, `"" or p.missing`: 1, `"\"\\\t\r\n" == "\"\\\t\r\n"`: 1})
	for _, source := range []string{`"a" == 1`, `"a"`, `"\q"`, `"unterminated`} {
		if _, err := compile(source); err == nil {
			t.Errorf("compile(%q) unexpectedly succeeded", source)
		}
	}
	c, err := NewCalculator(map[string]string{"role": `p.role == "admin"`, "digits": `p.n == "9007199254740993.000000"`})
	if err != nil {
		t.Fatal(err)
	}
	params := UserParams{"p": map[string]any{"role": "admin\x00ignored", "n": int64(9007199254740993)}}
	if matches, err := c.Process(params); err != nil || len(matches) != 2 {
		t.Fatalf("Process = %v, %v; want both rules", matches, err)
	}
}

func TestStringConditionalDemandAndLaziness(t *testing.T) {
	checkResults(t, map[string]int64{`(1 ? "yes" : p.missing) == "yes"`: 1, `(0 ? p.missing : (1 ? "yes" : p.other)) == "yes"`: 1})
	c, err := NewCalculator(map[string]string{"a": `(1 ? p.name : (0 ? p.no : p.other)) == "Alice"`})
	if err != nil {
		t.Fatal(err)
	}
	if matches, err := c.Process(UserParams{"p": map[string]any{"name": "Alice"}}); err != nil || len(matches) != 1 {
		t.Fatalf("Process = %v, %v; want a match", matches, err)
	}
	for _, source := range []string{`(1 ? "yes" : 0) == "yes"`, `("true" ? 1 : 0)`, `(0 ? p.a : 0) == "yes"`} {
		if _, err := compile(source); err == nil {
			t.Errorf("compile(%q) unexpectedly succeeded", source)
		}
	}
}

func TestProgramOwnsReusableEntry(t *testing.T) {
	p, err := newProgram(func(*EvaluationContext) int64 { return 42 })
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if got := p.entry(nil); got != 42 {
			t.Fatalf("entry call %d = %d; want 42", i, got)
		}
	}
}

func TestProgramRejectsMissingEntry(t *testing.T) {
	if _, err := newProgram(nil); err == nil {
		t.Fatal("nil entry unexpectedly loaded")
	}
}

func TestCompileExactConstants(t *testing.T) {
	for source, want := range map[string]int64{
		"-9223372036854775808": math.MinInt64, "9223372036854775807": math.MaxInt64, "0": 0, "-1": -1,
	} {
		p, err := compile(source)
		if err != nil {
			t.Fatalf("compile(%q): %v", source, err)
		}
		if got := p.entry(nil); got != want {
			t.Errorf("evaluate(%q) = %d; want %d", source, got, want)
		}
	}
	if _, err := compile("@"); err == nil {
		t.Fatal("invalid source unexpectedly compiled")
	}
}
