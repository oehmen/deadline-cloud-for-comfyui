// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// The value nodes' frontend: Int Values and Float Values show only the widgets of their mode, each
// node shows a preview line of what it makes, and Combine Values grows a slot each time a list is
// connected, with an output of the same type for each input.
import { app, type GraphNode, type NodeWidget, type SlotType } from "../../scripts/app.js";
import {
  COMBINE_NAMES,
  LIST,
  TOO_MANY_COMBINATIONS,
  combinePreview,
  valuePreview,
  type ValuePreview,
} from "./value_preview.js";

const INT_VALUES = "DeadlineIntValues";
const FLOAT_VALUES = "DeadlineFloatValues";
const TEXT_VALUES = "DeadlineTextValues";
const COMBINE_VALUES = "DeadlineCombineValues";
const CREATE_LIST = "CreateList";
const FOLDER_LOADER = "LoadImageDataSetFromFolder";
const VALUE_NODES = new Set([INT_VALUES, FLOAT_VALUES, TEXT_VALUES]);
const RANGE_WIDGETS = new Set(["start", "end", "step"]);
const VALUE_WIDGETS = ["mode", "start", "end", "step", "values"];
const PREVIEW = "preview";
// What a value node's line says when it can't know its values, as submitting says it.
const CONNECTED_FIELD = "A field is connected to another node";
const PREVIEW_TYPE = "deadline_values_preview";
const PREVIEW_HEIGHT = 20;
const ANY = "*";
// The markers the frontend draws Combine Values' slots with, from its definition: every input is
// optional, a hollow circle (RenderShape.HollowCircle), and every output a list, a grid
// (LiteGraph.GRID_SHAPE). Used when a frontend gives the definition's slots none to copy.
const OPTIONAL_INPUT_SHAPE = 7;
const LIST_OUTPUT_SHAPE = 6;

interface SlotShapes {
  input?: number;
  output?: number;
}

// Each Combine Values node's slot markers, as the frontend gave the slots of its definition.
const combineShapes = new WeakMap<GraphNode, SlotShapes>();

function slotShapes(node: GraphNode): SlotShapes {
  return (
    combineShapes.get(node) ?? {
      input: node.inputs[0]?.shape ?? OPTIONAL_INPUT_SHAPE,
      output: node.outputs[0]?.shape ?? LIST_OUTPUT_SHAPE,
    }
  );
}

function classOf(node: GraphNode | null | undefined): string | undefined {
  return node?.comfyClass ?? node?.type;
}

function graphNodes(): GraphNode[] {
  return app.graph?._nodes ?? app.graph?.nodes ?? [];
}

function widgetValues(node: GraphNode): Record<string, unknown> {
  return Object.fromEntries((node.widgets ?? []).map((widget) => [widget.name, widget.value]));
}

// Each value node's last preview, with the widget values it's from. The canvas draws a node many
// times a second, and a long range takes milliseconds to work out, so it's worked out again only
// when the widgets change.
const previews = new WeakMap<GraphNode, ValuePreview & { key: string }>();

// Whether a node's values come from fields connected to other nodes, which only a run knows: a
// field its mode uses, or one its mode hides that a list is connected to, which ComfyUI runs the
// node for each item of. Submitting refuses both.
function connectedField(node: GraphNode, values: Record<string, unknown>): boolean {
  const used =
    classOf(node) === TEXT_VALUES
      ? ["values"]
      : values.mode === LIST
        ? ["mode", "values"]
        : ["mode", "start", "end", "step"];
  return node.inputs.some((input, slot) => {
    const name = input.widget?.name;
    if (!name || !VALUE_WIDGETS.includes(name) || input.link == null) {
      return false;
    }
    return used.includes(name) || makesList(inputSource(node, slot));
  });
}

function describe(node: GraphNode): ValuePreview {
  const values = widgetValues(node);
  const connected = connectedField(node, values);
  const key = JSON.stringify([values.mode, values.start, values.end, values.step, values.values, connected]);
  let preview = previews.get(node);
  if (preview?.key !== key) {
    const made = connected ? { count: null, text: CONNECTED_FIELD } : valuePreview(classOf(node) ?? "", values);
    preview = { key, ...made };
    previews.set(node, preview);
  }
  return preview;
}

// The node and output an input comes from, through the old Reroute nodes, which don't run.
function inputSource(node: GraphNode, slot: number): { node: GraphNode; slot: number } | null {
  if (!node.graph) {
    return null;
  }
  let link = node.getInputLink(slot);
  let upstream = node.getInputNode(slot);
  for (let hops = 0; upstream?.type === "Reroute" && hops < 64; hops++) {
    link = upstream.getInputLink(0);
    upstream = upstream.getInputNode(0);
  }
  return upstream && link ? { node: upstream, slot: link.origin_slot } : null;
}

// Whether an output is a list, which adds each of its items to a Create List it's connected to:
// the value nodes, Combine Values, Create List and Load Image (from Folder), or any output the
// frontend draws as a list.
function makesList(source: { node: GraphNode; slot: number } | null): boolean {
  const classType = classOf(source?.node);
  if (!source || !classType) {
    return false;
  }
  return (
    VALUE_NODES.has(classType) ||
    [COMBINE_VALUES, CREATE_LIST, FOLDER_LOADER].includes(classType) ||
    source.node.outputs?.[source.slot]?.shape === LIST_OUTPUT_SHAPE
  );
}

// The count of each Combine Values a preview reaches, by how far back it is. A chain of Combine
// Values that each take two or more outputs of the one before reaches the first ones in twice as
// many ways for each node, so each is counted once for each preview.
type Counted = Map<GraphNode, Map<number, number | null>>;

// How many values a node's list has, when it's a value node, a Combine Values or a Create List.
function listCount(node: GraphNode | null, depth = 0, counted: Counted = new Map()): number | null {
  const classType = classOf(node);
  if (!node || !classType || depth > 32) {
    return null;
  }
  if (VALUE_NODES.has(classType)) {
    return describe(node).count;
  }
  if (classType === COMBINE_VALUES) {
    const known = counted.get(node);
    if (known?.has(depth)) {
      return known.get(depth)!;
    }
    const counts = combineCounts(node, depth + 1, counted);
    const count =
      counts.length && counts.every((count) => count !== null)
        ? counts.reduce<number>((product, count) => product * count!, 1)
        : null;
    counted.set(node, (known ?? new Map()).set(depth, count));
    return count;
  }
  if (classType === CREATE_LIST) {
    const sockets = node.inputs.flatMap((input, slot) =>
      /^(inputs\.)?input\d+$/.test(input.name) && input.link != null ? [slot] : [],
    );
    // A socket connected to a list adds each of its items, which only a run knows.
    return sockets.some((slot) => makesList(inputSource(node, slot))) ? null : sockets.length || null;
  }
  return null;
}

// The value count of each connected input of a Combine Values node.
function combineCounts(node: GraphNode, depth = 0, counted: Counted = new Map()): (number | null)[] {
  return node.inputs.flatMap((input, slot) =>
    input.link == null ? [] : [listCount(inputSource(node, slot)?.node ?? null, depth, counted)],
  );
}

// A node's preview line, and whether it says what's wrong with the node's values.
function previewLine(node: GraphNode): { text: string; error: boolean } {
  if (!VALUE_NODES.has(classOf(node) ?? "")) {
    const text = combinePreview(combineCounts(node));
    return { text, error: text === TOO_MANY_COMBINATIONS };
  }
  const { count, text } = describe(node);
  return { text, error: count === null };
}

interface CanvasColors {
  WIDGET_SECONDARY_TEXT_COLOR?: string;
  NODE_SUBTEXT_SIZE?: number;
  NODE_ERROR_COLOUR?: string;
}

// The red ComfyUI shows errors in: its color palette's error text, which follows the theme, or
// else the color LiteGraph outlines a node with errors in.
function errorColor(colors: CanvasColors): string {
  const root = globalThis.document?.documentElement;
  const themed = root ? getComputedStyle(root).getPropertyValue("--error-text").trim() : "";
  return themed || colors.NODE_ERROR_COLOUR || "#E00";
}

// No node is wide enough to show more characters of a preview line than this.
const MAX_DRAWN = 500;

// text, or as much of its start as fits in room, at least a character, with an ellipsis. A line
// that says what's wrong quotes the value, which can be a whole list typed without commas, so
// only its first MAX_DRAWN characters are measured, a few times, rather than once for each
// character it's cut by.
function fitText(ctx: CanvasRenderingContext2D, text: string, room: number): string {
  const chars: string[] = [];
  for (const char of text) {
    if (chars.length > MAX_DRAWN) {
      break;
    }
    chars.push(char);
  }
  if (chars.length <= MAX_DRAWN && ctx.measureText(text).width <= room) {
    return text;
  }
  const cut = (count: number) => `${chars.slice(0, count).join("")}…`;
  let [fits, tooLong] = [1, Math.min(chars.length, MAX_DRAWN) + 1];
  while (tooLong - fits > 1) {
    const middle = Math.floor((fits + tooLong) / 2);
    if (ctx.measureText(cut(middle)).width <= room) {
      fits = middle;
    } else {
      tooLong = middle;
    }
  }
  return cut(fits);
}

// The preview line, drawn like a widget's secondary text, or in red when it says what's wrong. It
// follows the widgets each time it's drawn, so it's always current, and it isn't saved in the
// workflow or sent in the prompt.
function addPreview(node: GraphNode) {
  if (node.widgets?.some((widget) => widget.name === PREVIEW)) {
    return;
  }
  node.addCustomWidget({
    name: PREVIEW,
    type: PREVIEW_TYPE,
    value: "",
    serialize: false,
    options: { serialize: false },
    draw(ctx, drawn, width, y, height) {
      const colors = (globalThis as { LiteGraph?: CanvasColors }).LiteGraph ?? {};
      const line = previewLine(drawn);
      const margin = 15;
      ctx.save();
      ctx.font = `${colors.NODE_SUBTEXT_SIZE ?? 12}px Inter, Arial, sans-serif`;
      // What's wrong with the values is in ComfyUI's error red, not a widget's secondary text.
      ctx.fillStyle = line.error ? errorColor(colors) : (colors.WIDGET_SECONDARY_TEXT_COLOR ?? "#999");
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(fitText(ctx, line.text, Math.max(0, width - margin * 2)), margin, y + (height || PREVIEW_HEIGHT) / 2);
      ctx.restore();
    },
    computeSize(width?: number): [number, number] {
      return [width ?? 0, PREVIEW_HEIGHT];
    },
  });
}

// Redraws every value node's preview, since a Combine Values' depends on the lists before it.
function refreshPreviews() {
  for (const node of graphNodes()) {
    if (VALUE_NODES.has(classOf(node) ?? "") || classOf(node) === COMBINE_VALUES) {
      node.widgets?.find((widget) => widget.name === PREVIEW)?.triggerDraw?.();
    }
  }
  graphNodes()[0]?.setDirtyCanvas(true, true);
}

// Resizes a node to the height of its visible slots and widgets, and redraws it. The frontend sizes
// a new node for every slot and widget its definition has, before nodeCreated hides or removes
// some, so this runs at once, even before the node is in a graph: whatever records its size
// next, such as the Vue node view's layout, gets the right one.
function relayout(node: GraphNode) {
  const [width] = node.size;
  const [, height] = node.computeSize();
  node.setSize([width, height]);
  if (node.graph) {
    node.setDirtyCanvas(true, true);
  }
}

// Int Values and Float Values show start, end and step for Range, and values for List.
function showMode(node: GraphNode) {
  const list = node.widgets?.find((widget) => widget.name === "mode")?.value === LIST;
  for (const widget of node.widgets ?? []) {
    const hidden = RANGE_WIDGETS.has(widget.name) ? list : widget.name === "values" ? !list : false;
    if (widget.hidden !== hidden) {
      widget.hidden = hidden;
      if (widget.options) {
        widget.options.hidden = hidden;
      }
    }
  }
  relayout(node);
}

// Runs after a node's saved slots and widget values are restored, as when a workflow loads, or the
// node is pasted, cloned with Alt-drag or put into a subgraph, which loadedGraphNode doesn't cover.
function afterConfigure(node: GraphNode, after: () => void) {
  const onConfigure = node.onConfigure;
  node.onConfigure = function (this: GraphNode, ...args: unknown[]) {
    const result = onConfigure?.apply(this, args);
    after();
    return result;
  };
}

// Lays a new node out again once it's in a graph, which can draw it.
function relayoutWhenAdded(node: GraphNode, after?: () => void) {
  const onAdded = node.onAdded;
  node.onAdded = function (this: GraphNode, ...args: unknown[]) {
    const result = onAdded?.apply(this, args);
    after?.();
    relayout(node);
    return result;
  };
}

function chain(widget: NodeWidget, after: () => void) {
  const callback = widget.callback;
  widget.callback = function (this: unknown, ...args: unknown[]) {
    const result = callback?.apply(this, args);
    after();
    return result;
  };
}

function setUpValueNode(node: GraphNode) {
  const hasMode = classOf(node) !== TEXT_VALUES;
  for (const widget of node.widgets ?? []) {
    if (!VALUE_WIDGETS.includes(widget.name)) {
      continue;
    }
    chain(widget, () => {
      if (hasMode && widget.name === "mode") {
        showMode(node);
      }
      refreshPreviews();
    });
  }
  addPreview(node);
  if (hasMode) {
    showMode(node);
    // A pasted node in List mode gets its mode only now.
    afterConfigure(node, () => showMode(node));
  } else {
    relayout(node);
  }
  relayoutWhenAdded(node);
}

// The type of what's connected to a Combine Values input, for its output.
function connectedType(node: GraphNode, slot: number): SlotType {
  const link = node.graph && node.inputs[slot]?.link != null ? node.getInputLink(slot) : null;
  if (!link) {
    return ANY;
  }
  const upstream = inputSource(node, slot);
  const type = (upstream ? upstream.node.outputs?.[upstream.slot]?.type : undefined) ?? link.type;
  return type === undefined || type === "" ? ANY : type;
}

function outputLinked(node: GraphNode, slot: number): boolean {
  return Boolean(node.outputs[slot]?.links?.length);
}

// Keeps one empty input after the last connected one, up to p, and an output for each input,
// typed like what's connected to it. Slots are only added and removed at the end, so each
// output's index stays its input's, as the node's outputs a to p are numbered.
function syncCombineSlots(node: GraphNode, shrink = true) {
  const shapes = slotShapes(node);
  const connected = node.inputs.map((input) => input.link != null);
  const wanted = Math.min(COMBINE_NAMES.length, connected.lastIndexOf(true) + 2);
  while (node.inputs.length < wanted) {
    // With its marker when it's added, which the Vue node view draws it with.
    node.addInput(COMBINE_NAMES[node.inputs.length], ANY, { shape: shapes.input });
  }
  while (
    shrink &&
    node.inputs.length > Math.max(wanted, 1) &&
    node.inputs[node.inputs.length - 1].link == null &&
    !outputLinked(node, node.inputs.length - 1)
  ) {
    node.removeInput(node.inputs.length - 1);
  }
  while (node.outputs.length < node.inputs.length) {
    node.addOutput(COMBINE_NAMES[node.outputs.length], ANY, { shape: shapes.output });
  }
  while (shrink && node.outputs.length > node.inputs.length && !outputLinked(node, node.outputs.length - 1)) {
    node.removeOutput(node.outputs.length - 1);
  }
  // Every slot gets a's marker, including ones a workflow saved without it.
  for (const input of node.inputs) {
    input.shape = shapes.input;
  }
  for (const output of node.outputs) {
    output.shape = shapes.output;
  }
  node.inputs.forEach((input, slot) => {
    const output = node.outputs[slot];
    if (output) {
      output.type = connectedType(node, slot);
      output.label = input.label ?? input.name;
    }
  });
  relayout(node);
}

function setUpCombineValues(node: GraphNode, created: boolean) {
  // The definition's slots have the frontend's markers, before any is removed or a workflow's
  // saved slots replace them.
  combineShapes.set(node, {
    input: node.inputs.find((input) => input.shape !== undefined)?.shape ?? OPTIONAL_INPUT_SHAPE,
    output: node.outputs.find((output) => output.shape !== undefined)?.shape ?? LIST_OUTPUT_SHAPE,
  });
  if (created) {
    // The node defines all 16 inputs and outputs. A new node starts with a alone.
    while (node.inputs.length > 1) {
      node.removeInput(node.inputs.length - 1);
    }
    while (node.outputs.length > 1) {
      node.removeOutput(node.outputs.length - 1);
    }
  }
  const onConnectionsChange = node.onConnectionsChange;
  node.onConnectionsChange = function (this: GraphNode, ...args: unknown[]) {
    const result = onConnectionsChange?.apply(this, args);
    // Loading a workflow restores its links one by one. loadedGraphNode syncs the slots after.
    if (!app.configuringGraph) {
      // After the frontend has finished connecting or disconnecting the link.
      queueMicrotask(() => {
        syncCombineSlots(node);
        refreshPreviews();
      });
    }
    return result;
  };
  addPreview(node);
  syncCombineSlots(node);
  // A pasted node's links are connected again after this, so no slot is removed yet.
  afterConfigure(node, () => syncCombineSlots(node, false));
  relayoutWhenAdded(node, () => syncCombineSlots(node));
}

app.registerExtension({
  name: "DeadlineCloud.ValueNodes",
  nodeCreated(node) {
    const classType = classOf(node);
    if (classType && VALUE_NODES.has(classType)) {
      setUpValueNode(node);
    } else if (classType === COMBINE_VALUES) {
      setUpCombineValues(node, true);
    }
  },
  loadedGraphNode(node) {
    const classType = classOf(node);
    if (classType === INT_VALUES || classType === FLOAT_VALUES) {
      showMode(node);
    } else if (classType === COMBINE_VALUES) {
      syncCombineSlots(node);
    }
  },
  afterConfigureGraph() {
    refreshPreviews();
  },
});
