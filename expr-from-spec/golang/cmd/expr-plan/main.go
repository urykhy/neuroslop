// Command expr-plan describes a compiled expression without executing it.
package main

import (
	"fmt"
	"os"

	"example.com/expr"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: expr-plan EXPRESSION")
		os.Exit(2)
	}
	plan, err := expr.InspectPlan(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	fmt.Print(plan)
}
