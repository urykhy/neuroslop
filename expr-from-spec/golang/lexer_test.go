package expr

import (
	"errors"
	"slices"
	"testing"
)

func TestLexSignedIntegerTokens(t *testing.T) {
	got, err := lex("  -42 ")
	want := []token{{tokenMinus, "-", 2}, {tokenInteger, "42", 3}, {tokenEOF, "", 6}}
	if err != nil || !slices.Equal(got, want) {
		t.Fatalf("lex = %v, %v; want %v", got, err, want)
	}
}

func TestLexInvalidBytePosition(t *testing.T) {
	_, err := lex("42\t@")
	var invalid *syntaxError
	if !errors.As(err, &invalid) || invalid.pos != 3 {
		t.Fatalf("lex error = %v; want invalid byte at position 3", err)
	}
}
