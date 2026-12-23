// The list of variables: those the person chose, with the parts of the ones they opened.

import { isComposite, partsOf } from "./values.js";

const FEW = 12;

export class VariableList {
  // ask(what, details) sends an order; blame(button, name) tells who changed a variable.
  constructor(list, ask, blame) {
    Object.assign(this, { list, ask, blame });
    this.game = "";
    this.chosen = [];
    this.opened = new Set();
    this.values = {};
  }

  start(game, names) {
    this.game = game;
    const kept = JSON.parse(localStorage.getItem(this.place()) ?? "null");
    this.choose(kept ?? (names.length <= FEW ? names : []));
  }

  place() {
    return `variables of ${this.game}`;
  }

  add(name) {
    if (!this.chosen.includes(name)) this.keep([...this.chosen, name]);
  }

  keep(names) {
    localStorage.setItem(this.place(), JSON.stringify(names));
    this.choose(names);
  }

  choose(names) {
    this.chosen = names;
    this.follow();
    this.draw();
  }

  follow() {
    this.ask("show", { names: [...new Set([...this.chosen, ...this.opened])] });
  }

  toggle(expression) {
    if (!this.opened.delete(expression)) this.opened.add(expression);
    this.follow();
    this.draw();
  }

  show(values) {
    this.values = values;
    this.draw();
  }

  rows() {
    const rows = [];
    const add = (expression, label, text, depth) => {
      rows.push({ expression, label, text, depth });
      if (!this.opened.has(expression) || !text || !isComposite(text)) return;
      for (const part of partsOf(expression, this.values[expression] ?? text))
        add(part.expression, part.label, part.text, depth + 1);
    };
    for (const name of this.chosen) add(name, name, this.values[name], 0);
    return rows;
  }

  draw() {
    const rows = this.rows();
    const shape = JSON.stringify(rows.map(({ expression, text }) => [expression, isComposite(text ?? "")]));
    if (shape !== this.shape) {
      this.list.replaceChildren(...rows.map((row) => this.line(row)));
      this.shape = shape;
    }
    rows.forEach(({ text }, index) => write(this.list.children[index], text));
  }

  line({ expression, label, text, depth }) {
    const line = document.createElement("li");
    line.style.setProperty("--depth", depth);
    const composite = isComposite(text ?? "");
    const name = document.createElement(composite ? "button" : "label");
    name.textContent = label;
    name.title = expression ?? "";
    name.className = "name";
    if (composite) {
      name.setAttribute("aria-expanded", this.opened.has(expression));
      name.onclick = () => this.toggle(expression);
    }
    line.append(name, composite || !expression ? quiet() : this.field(expression));
    if (expression) line.append(this.asker(expression));
    if (depth === 0) line.append(this.remover(expression));
    return line;
  }

  field(expression) {
    const field = document.createElement("input");
    field.className = "value";
    field.spellcheck = false;
    field.setAttribute("aria-label", `Value of ${expression}`);
    field.onchange = async () => {
      await this.ask("set", { name: expression, value: field.value });
      field.blur();
    };
    field.onkeydown = ({ key }) => key === "Escape" && field.blur();
    return field;
  }

  asker(expression) {
    const button = document.createElement("button");
    button.textContent = "Who changed it?";
    button.title = "The line of code that gave it the value it has";
    button.onclick = () => this.blame(button, expression);
    return button;
  }

  remover(name) {
    const button = document.createElement("button");
    button.textContent = "✕";
    button.setAttribute("aria-label", `Stop showing ${name}`);
    button.onclick = () => this.keep(this.chosen.filter((each) => each !== name));
    return button;
  }
}

function quiet() {
  const value = document.createElement("span");
  value.className = "value";
  return value;
}

function write(line, text = "") {
  const value = line.querySelector(".value");
  if (document.activeElement === value) return;
  const field = value.matches("input") ? "value" : "textContent";
  line.classList.toggle("changed", value[field] !== "" && value[field] !== text);
  value[field] = text;
}
