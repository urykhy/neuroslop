package expr

import (
	"slices"
	"testing"
)

func TestByteLengthAndSubstring(t *testing.T) {
	checkResults(t, map[string]int64{
		`length("a\"b")`: 3, `length("é")`: 2, `substr("hello",1,9223372036854775807) == "ello"`: 1,
		`substr("x",9223372036854775807,1) == ""`: 1, `substr(substr("abcd",1,3),1,1) == "c"`: 1,
	})
	for _, source := range []string{`length(1)`, `length()`, `length(substr("x",0.5,1))`, `length(substr("x",-1,1))`, `length(substr("x",0,p.n))`} {
		if _, err := compile(source); err == nil {
			t.Errorf("compile(%q) unexpectedly succeeded", source)
		}
	}
}

func TestLikeValidatesWholePatternAndMatchesCodePoints(t *testing.T) {
	checkResults(t, map[string]int64{
		`like("é","_")`: 1, `LiKe("ab","a%")`: 1, `like("Ab","a%")`: 0,
		`like("a%b","a!%b","!")`: 1, `like("banana","%n%a")`: 1, `like("abc","b")`: 0,
		"like(\"\xff\xfe\",\"__\")": 1,
	})
	for _, source := range []string{`like("no","x!q","!")`, `like("no","x!","!")`, `like("no","x","!!")`} {
		c, err := NewCalculator(map[string]string{"a": source})
		if err != nil {
			t.Fatal(err)
		}
		if _, err := c.Process(nil); err == nil {
			t.Errorf("evaluate(%q) unexpectedly succeeded", source)
		}
	}
}

func TestSubstringCacheOnlyForDirectParameters(t *testing.T) {
	c, err := loadCalculator(map[string]string{
		"a": `substr(p.name,0,2) == "Al"`, "b": `substr(p.name,0,2) < "Z"`,
		"c": `substr(p.name,0,1) != "Z"`, "d": `substr(substr("abcd",1,3),1,1) == "c"`,
	}, compiler{countTypedReads: true})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	for i, name := range []string{"Alice", "John"} {
		want := [][]string{{"a", "b", "c", "d"}, {"b", "c", "d"}}[i]
		got, err := c.ProcessWithContext(UserParams{"p": map[string]any{"name": name}}, context)
		if err != nil || !slices.Equal(got, want) || len(context.substrings) != 2 ||
			context.typedCounts != (typedReadCounts{hits: 1, misses: 1, lookups: 1}) {
			t.Fatalf("Process(%q) = %v, %v; slices=%v typed=%+v", name, got, err, context.substrings, context.typedCounts)
		}
	}
}
