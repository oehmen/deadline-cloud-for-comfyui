// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// Stands in for ComfyUI's scripts/api.js. Each POST goes to the handler for its path, and
// emit() delivers a server event as ComfyUI's websocket would.
const listeners = {};
export const api = {
  // ComfyUI's ID for this tab's websocket.
  clientId: "tab-1",
  handlers: {},
  calls: [],
  addEventListener(name, listener) {
    (listeners[name] ??= []).push(listener);
  },
  emit(name, detail) {
    for (const listener of listeners[name] ?? []) {
      listener({ detail });
    }
  },
  async fetchApi(path, init) {
    const body = JSON.parse(init.body);
    api.calls.push({ path, body });
    let result;
    try {
      result = await api.handlers[path](body);
    } catch (error) {
      // A route's refusal, such as 409, comes back as a response. Any other error is a network one.
      if (error.status) {
        return { ok: false, status: error.status, json: async () => ({ error: error.message }) };
      }
      throw error;
    }
    return { ok: true, status: 200, json: async () => result };
  },
};
