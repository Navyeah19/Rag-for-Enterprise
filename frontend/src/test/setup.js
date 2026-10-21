import '@testing-library/jest-dom/vitest';
import { afterEach } from 'vitest';
import { cleanup } from '@testing-library/react';

// framer-motion's reduced-motion hook reads matchMedia at render time; jsdom
// does not implement it.
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }),
});

// framer-motion's whileInView reads IntersectionObserver at mount time, and jsdom
// does not implement it. Reporting each observed element as visible keeps
// scroll-revealed content reachable in tests.
class StubIntersectionObserver {
  constructor(callback) {
    this.callback = callback;
  }

  observe(target) {
    this.callback([{ isIntersecting: true, target }], this);
  }

  unobserve() {}

  disconnect() {}

  takeRecords() {
    return [];
  }
}

window.IntersectionObserver = window.IntersectionObserver || StubIntersectionObserver;

afterEach(() => {
  cleanup();
});
