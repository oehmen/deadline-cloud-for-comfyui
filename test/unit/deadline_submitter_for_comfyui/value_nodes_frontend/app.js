// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// Stands in for ComfyUI's scripts/app.js for deadline_values.js: it keeps the extensions that
// register, and a graph whose nodes the harness adds.
export const app = {
  extensions: [],
  configuringGraph: false,
  graph: { _nodes: [], extra: {} },
  registerExtension(extension) {
    app.extensions.push(extension);
  },
};
