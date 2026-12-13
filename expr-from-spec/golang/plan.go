package expr

import (
	"fmt"
	"strconv"
	"strings"
)

// InspectPlan returns a textual description of the typed Go evaluation plan
// for source, without evaluating it or binding any inputs.
func InspectPlan(source string) (string, error) {
	var c compiler
	if _, err := c.compile(source); err != nil {
		return "", err
	}
	ordered := make([]structuralKey, len(c.nodes)+1)
	for node, id := range c.nodes {
		ordered[id] = node
	}
	var plan strings.Builder
	for id, node := range ordered[1:] {
		id++
		fmt.Fprintf(&plan, "%%%d = %s %s", id, node.kind, node.op)
		if node.op == "binary" {
			n, _ := strconv.Atoi(node.literal)
			fmt.Fprintf(&plan, " %q", operatorText(tokenKind(n)))
		} else if node.literal != "" || node.op == "literal" {
			fmt.Fprintf(&plan, " %q", node.literal)
		}
		for _, child := range node.children {
			if child != 0 {
				fmt.Fprintf(&plan, " %%%d", child)
			}
		}
		if slot, ok := c.opSlots[id]; ok {
			fmt.Fprintf(&plan, " [operation slot %d]", slot)
		}
		plan.WriteByte('\n')
	}
	fmt.Fprintf(&plan, "entry int64 <- %%%d\n", c.entryIdentity)
	return plan.String(), nil
}

func (k readKind) String() string {
	return [...]string{"int64", "float64", "string"}[k]
}
