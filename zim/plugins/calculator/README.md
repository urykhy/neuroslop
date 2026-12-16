# Calculator for Zim

Insert a calculator block anywhere on a wiki page in Zim 0.76.3. It works
offline and needs no extra runtime or build step.

```sh
sh install.sh calculator
```

Restart Zim, enable **Calculator** in **Edit → Preferences → Plugins**, then
choose **Insert → Calculator**. Edit formulas on the left; their results
update on the right after a short typing pause. For example:

```text
price = 12.50              12.50
quantity = 3                   3
total = price * quantity   37.50
```

- Use one expression or assignment per line. Blank lines and lines starting
  with `#` are allowed. Names are case-sensitive and local to the block; a
  formula can reference a variable defined below it.
- The editor highlights numbers, variables, built-in functions, operators,
  and comments as you type. Highlighting adapts to light and dark themes and
  does not add formatting to the saved formulas.
- Operators: `+`, `-`, `*`, `/`, `%`, and `^` (or `**`) for integer powers.
  Functions: `abs`, `sqrt`, `min`, `max`, `round`, `floor`, and `ceil`.
  Use `.` for decimals and commas between function arguments.
- Invalid expressions, duplicate names, and cycles show an error on affected
  lines without stopping the rest of the block. Hover over the result for details.
- The saved wiki page includes the formulas and results, separated by `⇒`.
  Editing in Zim regenerates results from the formulas; cached numbers are
  never used as inputs. HTML export displays the block as a two-column table.

Run `sh test.sh calculator` for unit tests or `sh test.sh calculator --gtk`
for the Zim smoke test.
