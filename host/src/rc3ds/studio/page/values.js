// Reads values as the studio writes them, such as {frames = 12, at = {1, 2}, name = "a, b"}.

export const isComposite = (text) => text.startsWith("{");

// What a composite holds: the expression that names each part, and its text.
export function partsOf(expression, text) {
  const parts = [];
  for (const each of split(text.slice(1, -1))) {
    const named = /^([A-Za-z_]\w*) = /.exec(each);
    if (named) {
      parts.push({ expression: `${expression}.${named[1]}`, label: named[1], text: each.slice(named[0].length) });
    } else if (each.startsWith("...")) {
      parts.push({ expression: null, label: "", text: each });
    } else {
      const label = `[${parts.length}]`;
      parts.push({ expression: expression + label, label, text: each });
    }
  }
  return parts;
}

function split(text) {
  const parts = [];
  let depth = 0;
  let quote = "";
  let from = 0;
  for (let at = 0; at < text.length; at++) {
    const letter = text[at];
    if (quote) {
      if (letter === "\\") at++;
      else if (letter === quote) quote = "";
    } else if (letter === '"' || letter === "'") quote = letter;
    else if (letter === "{") depth++;
    else if (letter === "}") depth--;
    else if (letter === "," && depth === 0) {
      parts.push(text.slice(from, at));
      from = at + 2;
    }
  }
  if (from < text.length) parts.push(text.slice(from));
  return parts;
}
