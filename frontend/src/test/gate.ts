// Test helper: a promise that the test resolves with `release`. A fake API handler awaits
// `promise` to stay slow until the test lets it answer.
export function gate(): { promise: Promise<void>; release: () => void } {
  let release: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}
