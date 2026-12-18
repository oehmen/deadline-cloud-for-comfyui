// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// Runs the real deadline_values.js against nodes that lay themselves out like LiteGraph's: a row for
// each slot pair, and each visible widget's height. The frontend sizes a new node for every slot
// and widget its definition has before calling nodeCreated, as LiteGraph does. Prints what each
// scenario measured as JSON, for test_value_nodes_frontend.py to check.
import { app } from "./scripts/app.js";

const SLOT = 20;
// The markers the frontend gives the slots of a node's definition: an optional input is a hollow
// circle (RenderShape.HollowCircle) and a list output a grid (LiteGraph.GRID_SHAPE).
const HOLLOW_CIRCLE = 7;
const GRID = 6;
const WIDGET = 20;
const PADDING = 8;
const NAMES = "abcdefghijklmnop".split("");

class FakeNode {
  constructor(classType, inputs, outputs, widgets, shapes = {}) {
    this.id = Math.floor(Math.random() * 1e6);
    this.type = classType;
    this.comfyClass = classType;
    this.inputs = inputs.map((name) => ({ name, type: "*", link: null, shape: shapes.input }));
    this.outputs = outputs.map((name) => ({ name, type: "*", links: null, shape: shapes.output }));
    this.widgets = widgets.map((name) => ({ name, value: name === "mode" ? "Range" : 1, options: {} }));
    this.graph = null;
    this.size = [140, 0];
    this.size = this.computeSize();
  }
  computeSize() {
    const rows = Math.max(this.inputs.length, this.outputs.length, 1) * SLOT;
    const widgets = this.widgets
      .filter((widget) => !widget.hidden)
      .reduce((height, widget) => height + (widget.computeSize?.(this.size[0])[1] ?? WIDGET), 0);
    return [210, rows + widgets + PADDING];
  }
  addInput(name, type, extra) {
    const slot = Object.assign({ name, type, link: null }, extra);
    this.inputs.push(slot);
    return slot;
  }
  addOutput(name, type, extra) {
    const slot = Object.assign({ name, type, links: null }, extra);
    this.outputs.push(slot);
    return slot;
  }
  removeInput(slot) {
    this.inputs.splice(slot, 1);
  }
  removeOutput(slot) {
    this.outputs.splice(slot, 1);
  }
  addCustomWidget(widget) {
    this.widgets.push(widget);
    return widget;
  }
  getInputNode() {
    return null;
  }
  getInputLink(slot) {
    return this.inputs[slot]?.link != null ? { origin_id: 1, origin_slot: 0, type: "INT" } : null;
  }
  setSize(size) {
    if (!this.graph && this.mustBeInGraphToResize) {
      throw new Error("NullGraphError");
    }
    this.size = [...size];
  }
  setDirtyCanvas() {
    if (!this.graph) {
      throw new Error("NullGraphError: Attempted to access LGraph reference that was null");
    }
  }
}

await import("./extension/web/deadline_values.js");
const [extension] = app.extensions;
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const height = (node) => ({ height: node.size[1], content: node.computeSize()[1] });
const slots = (node) => ({ inputs: node.inputs.map((s) => s.name), outputs: node.outputs.map((s) => `${s.name}:${s.type}`) });
function add(node) {
  node.graph = app.graph;
  app.graph._nodes.push(node);
  node.onAdded?.(app.graph);
}

const result = {};
// A new Int Values, as the search box or the node library makes it: nodeCreated runs before the
// node is in a graph. It hides values in Range mode, so it's as tall as the widgets it shows.
const ints = new FakeNode("DeadlineIntValues", [], ["INT"], ["mode", "start", "end", "step", "values"]);
extension.nodeCreated(ints);
result.intCreated = { ...height(ints), hidden: ints.widgets.filter((w) => w.hidden).map((w) => w.name) };
add(ints);
result.intAdded = height(ints);
const texts = new FakeNode("DeadlineTextValues", [], ["STRING"], ["values"]);
extension.nodeCreated(texts);
result.textCreated = height(texts);
// A new Combine Values, as the search box or the node library makes it: nodeCreated runs before
// the node is in a graph.
const combine = new FakeNode("DeadlineCombineValues", NAMES, NAMES, []);
result.combineDefined = height(combine);
extension.nodeCreated(combine);
result.combineCreated = { ...height(combine), ...slots(combine) };
add(combine);
result.combineAdded = height(combine);
// A workflow saved with a node taller than its slots.
const saved = new FakeNode("DeadlineCombineValues", ["a"], ["a"], []);
extension.nodeCreated(saved);
add(saved);
saved.size = [225, 400];
extension.loadedGraphNode(saved);
result.combineLoadedTall = height(saved);
// A pasted, cloned or subgraphed Int Values in List mode: LiteGraph creates the node, which starts
// in Range mode, then restores its widget values and calls onConfigure.
const pasted = new FakeNode("DeadlineIntValues", [], ["INT"], ["mode", "start", "end", "step", "values"]);
extension.nodeCreated(pasted);
pasted.widgets.find((w) => w.name === "mode").value = "List";
pasted.widgets.find((w) => w.name === "values").value = "42, 7";
pasted.onConfigure?.({});
result.pastedList = { ...height(pasted), shown: pasted.widgets.filter((w) => !w.hidden && w.name !== "preview").map((w) => w.name) };
// The preview is worked out again when the widget values change, and only then.
const floats = new FakeNode("DeadlineFloatValues", [], ["FLOAT"], ["mode", "start", "end", "step", "values"]);
const set = (node, name, value) => (node.widgets.find((w) => w.name === name).value = value);
set(floats, "start", 0);
set(floats, "end", 99.99);
set(floats, "step", 0.01);
set(floats, "values", "");
extension.nodeCreated(floats);
const preview = floats.widgets.find((w) => w.name === "preview");
let drawn = null;
const ctx = { save() {}, restore() {}, measureText: (t) => ({ width: t.length }), fillText: (t) => (drawn = t) };
preview.draw(ctx, floats, 1000, 0, 20);
const firstText = drawn;
preview.draw(ctx, floats, 1000, 0, 20);
const againText = drawn;
set(floats, "end", 1.0);
preview.draw(ctx, floats, 1000, 0, 20);
result.preview = { firstText, againText, changedText: drawn };
// What's wrong with a node's values is drawn in ComfyUI's error red: the color palette's error text,
// or LiteGraph's node error color without one. A valid list is the widgets' secondary text.
globalThis.LiteGraph = { WIDGET_SECONDARY_TEXT_COLOR: "#999", NODE_ERROR_COLOUR: "#E00" };
const painted = { save() {}, restore() {}, measureText: (t) => ({ width: t.length }), fillText(t) { this.drawn = [t, this.fillStyle]; } };
const repeated = new FakeNode("DeadlineIntValues", [], ["INT"], ["mode", "start", "end", "step", "values"]);
set(repeated, "mode", "List");
set(repeated, "values", "1, 2, 1");
extension.nodeCreated(repeated);
const line = () => {
  repeated.widgets.find((w) => w.name === "preview").draw(painted, repeated, 1000, 0, 20);
  return painted.drawn;
};
result.colors = { withoutTheme: line() };
globalThis.document = { documentElement: {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: (name) => (name === "--error-text" ? " #ff4444" : "") });
result.colors.withTheme = line();
set(repeated, "values", "1, 2");
result.colors.valid = line();
// Combine Values of lists that make more combinations than the node makes says so in the same red.
const hundred = () => {
  const node = new FakeNode("DeadlineIntValues", [], ["INT"], ["mode", "start", "end", "step", "values"]);
  set(node, "end", 101);
  extension.nodeCreated(node);
  return node;
};
const sources = [hundred(), hundred()];
const grid = new FakeNode("DeadlineCombineValues", NAMES, NAMES, []);
extension.nodeCreated(grid);
add(grid);
grid.inputs = ["a", "b", "c"].map((name, slot) => ({ name, type: "*", link: slot < 2 ? 30 + slot : null }));
grid.getInputNode = (slot) => sources[slot] ?? null;
const combined = () => {
  grid.widgets.find((w) => w.name === "preview").draw(painted, grid, 1000, 0, 20);
  return painted.drawn;
};
result.colors.tooManyCombinations = combined();
set(sources[1], "end", 99);
result.colors.combinations = combined();
delete globalThis.LiteGraph;
delete globalThis.document;
delete globalThis.getComputedStyle;
// Combine Values' slots after a, with the markers its definition's slots have.
const markers = (node) => ({
  inputs: node.inputs.map((s) => `${s.name}:${s.shape}`),
  outputs: node.outputs.map((s) => `${s.name}:${s.shape}`),
});
const shaped = new FakeNode("DeadlineCombineValues", NAMES, NAMES, [], { input: HOLLOW_CIRCLE, output: GRID });
extension.nodeCreated(shaped);
add(shaped);
result.shapesCreated = markers(shaped);
for (const slot of [0, 1]) {
  shaped.inputs[slot].link = 10 + slot;
  shaped.onConnectionsChange?.(1, slot, true);
  await settle();
}
result.shapesGrown = markers(shaped);
// A workflow saved with markers on a's slots only. LiteGraph creates the node from its definition,
// then restores the saved slots.
const restored = new FakeNode("DeadlineCombineValues", NAMES, NAMES, [], { input: HOLLOW_CIRCLE, output: GRID });
extension.nodeCreated(restored);
restored.inputs = ["a", "b", "c"].map((name, slot) => ({ name, type: "*", link: slot < 2 ? 20 + slot : null, ...(slot ? {} : { shape: HOLLOW_CIRCLE }) }));
restored.outputs = ["a", "b", "c"].map((name, slot) => ({ name, type: "*", links: null, ...(slot ? {} : { shape: GRID }) }));
restored.onConfigure?.({});
add(restored);
extension.loadedGraphNode(restored);
result.shapesRestored = markers(restored);
// A chain of Combine Values that each take a and b from the one before, which reaches the first
// ones in twice as many ways for each node.
const VALUE_WIDGETS = ["mode", "start", "end", "step", "values"];
let before = new FakeNode("DeadlineIntValues", [], ["INT"], VALUE_WIDGETS);
set(before, "end", 2);
extension.nodeCreated(before);
for (let step = 0; step < 30; step++) {
  const node = new FakeNode("DeadlineCombineValues", NAMES, NAMES, []);
  extension.nodeCreated(node);
  add(node);
  const upstream = before;
  node.inputs = ["a", "b", "c"].map((name, slot) => ({ name, type: "*", link: slot < 2 ? 100 + slot : null }));
  node.getInputNode = (slot) => (slot < 2 ? upstream : null);
  before = node;
}
const started = performance.now();
before.widgets.find((w) => w.name === "preview").draw(painted, before, 1000, 0, 20);
result.chain = { text: painted.drawn[0], ms: performance.now() - started };
// Seeds typed with spaces instead of commas are one value, which the line quotes.
const typed = new FakeNode("DeadlineIntValues", [], ["INT"], VALUE_WIDGETS);
set(typed, "mode", "List");
set(typed, "values", Array.from({ length: 4000 }, (_, index) => 1000000 + index).join(" "));
extension.nodeCreated(typed);
let measures = 0;
const counting = {
  save() {},
  restore() {},
  measureText: (t) => {
    measures++;
    return { width: t.length };
  },
  fillText(t) {
    this.drawn = t;
  },
};
typed.widgets.find((w) => w.name === "preview").draw(counting, typed, 100, 0, 20);
result.longLine = { text: counting.drawn, measures };
// A Combine Values input from output b of another, through an old Reroute node.
const typedSource = new FakeNode("DeadlineCombineValues", ["a", "b"], ["a", "b"], []);
typedSource.outputs = [
  { name: "a", type: "INT", links: [1] },
  { name: "b", type: "FLOAT", links: [2] },
];
const reroute = new FakeNode("Reroute", [""], [""], []);
reroute.inputs[0].link = 2;
reroute.getInputNode = () => typedSource;
reroute.getInputLink = () => ({ origin_id: typedSource.id, origin_slot: 1, type: "FLOAT" });
const rerouted = new FakeNode("DeadlineCombineValues", NAMES, NAMES, []);
extension.nodeCreated(rerouted);
add(rerouted);
rerouted.inputs[0].link = 40;
rerouted.getInputNode = (slot) => (slot === 0 ? reroute : null);
rerouted.getInputLink = (slot) => (slot === 0 ? { origin_id: reroute.id, origin_slot: 0, type: "*" } : null);
rerouted.onConnectionsChange?.(1, 0, true);
await settle();
result.rerouted = slots(rerouted).outputs;
// Fields connected to other nodes, whose values only a run knows.
globalThis.LiteGraph = { WIDGET_SECONDARY_TEXT_COLOR: "#999", NODE_ERROR_COLOUR: "#E00" };
const lineOf = (node) => {
  node.widgets.find((w) => w.name === "preview").draw(painted, node, 1000, 0, 20);
  return painted.drawn;
};
const widgetInput = (name, upstream) => ({ name, type: "*", widget: { name }, link: upstream ? 50 : null });
const wired = (name, upstream, mode = "Range") => {
  const node = new FakeNode("DeadlineIntValues", [], ["INT"], VALUE_WIDGETS);
  set(node, "mode", mode);
  set(node, "end", 4);
  set(node, "values", "1, 2");
  extension.nodeCreated(node);
  add(node);
  node.inputs = [widgetInput(name, upstream)];
  node.getInputNode = () => upstream;
  return node;
};
const primitive = new FakeNode("PrimitiveInt", [], ["INT"], []);
const prompts = new FakeNode("DeadlineTextValues", [], ["STRING"], ["values"]);
set(prompts, "values", "a\nb\nc");
extension.nodeCreated(prompts);
result.connected = {
  used: lineOf(wired("end", primitive)),
  hiddenList: lineOf(wired("values", prompts)),
  hiddenValue: lineOf(wired("values", primitive)),
  unlinked: lineOf(wired("end", null)),
};
// A Create List of a list, and of single values, into Combine Values.
const createList = (upstream) => {
  const node = new FakeNode("CreateList", ["inputs.input0", "inputs.input1"], ["*"], []);
  node.graph = app.graph;
  node.inputs[0].link = 60;
  node.getInputNode = (slot) => (slot === 0 ? upstream : null);
  return node;
};
const threeSeeds = new FakeNode("DeadlineIntValues", [], ["INT"], VALUE_WIDGETS);
set(threeSeeds, "end", 3);
extension.nodeCreated(threeSeeds);
const combineOf = (first) => {
  const node = new FakeNode("DeadlineCombineValues", NAMES, NAMES, []);
  extension.nodeCreated(node);
  add(node);
  node.inputs = ["a", "b", "c"].map((name, slot) => ({ name, type: "*", link: slot < 2 ? 70 + slot : null }));
  node.getInputNode = (slot) => [first, threeSeeds][slot] ?? null;
  return node;
};
const fourSeeds = new FakeNode("DeadlineIntValues", [], ["INT"], VALUE_WIDGETS);
extension.nodeCreated(fourSeeds);
result.createList = {
  ofAList: lineOf(combineOf(createList(fourSeeds))),
  ofValues: lineOf(combineOf(createList(primitive))),
};
delete globalThis.LiteGraph;
console.log(JSON.stringify(result));
