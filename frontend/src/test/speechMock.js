// Deterministic Web Speech API mock for tests. jsdom does not implement
// SpeechRecognition, so tests inject this fake and drive the lifecycle
// (start / end / error) synchronously through the captured instances.

let instances = [];

export class FakeSpeechRecognition {
  constructor() {
    this.listeners = {};
    this.started = false;
    this.stopped = false;
    this.aborted = false;
    this.lang = '';
    this.continuous = false;
    this.interimResults = false;
  }

  addEventListener(type, handler) {
    (this.listeners[type] = this.listeners[type] || []).push(handler);
    return this;
  }

  removeEventListener(type, handler) {
    this.listeners[type] = (this.listeners[type] || []).filter(
      (candidate) => candidate !== handler
    );
    return this;
  }

  dispatch(type, event = {}) {
    const handlers = [...(this.listeners[type] || [])];
    const propertyHandler = this[`on${type}`];
    if (typeof propertyHandler === 'function') handlers.push(propertyHandler);
    handlers.forEach((handler) => handler(event));
    return this;
  }

  start() {
    this.started = true;
    this.stopped = false;
    return this.dispatch('start');
  }

  stop() {
    this.stopped = true;
    return this.dispatch('end');
  }

  abort() {
    this.aborted = true;
    return this.dispatch('end');
  }
}

export const installFakeSpeechRecognition = () => {
  instances = [];
  const createInstance = () => {
    const instance = new FakeSpeechRecognition();
    instances.push(instance);
    return instance;
  };
  window.SpeechRecognition = class {
    constructor() {
      return createInstance();
    }
  };
  window.webkitSpeechRecognition = window.SpeechRecognition;
  return instances;
};

export const getSpeechInstances = () => instances;

export const clearSpeechInstances = () => {
  instances = [];
  delete window.SpeechRecognition;
  delete window.webkitSpeechRecognition;
};
