export function successiveStates<State>(
  initial: State,
  advance: (current: State) => Promise<State>,
): AsyncIterable<State> {
  const follow = async (previous: Promise<State> | undefined) =>
    previous === undefined ? initial : await advance(await previous);
  return {
    [Symbol.asyncIterator]: () => {
      let latest: Promise<State> | undefined;
      return {
        next: async () => {
          latest = follow(latest);
          return { done: false, value: await latest };
        },
      };
    },
  };
}
