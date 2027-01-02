export interface CountedNoun {
  readonly one: string;
  readonly other: string;
}

export function nounForCount(count: number, noun: CountedNoun): string {
  return count === 1 ? noun.one : noun.other;
}
