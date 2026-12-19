/**
 * The palindrome toy (contracts/messages.md, examples.CheckPalindrome and examples.CountPalindromes), example-e's own.
 *
 * `examples.CheckPalindrome{word}` replies `Palindrome{word, palindrome}`, `palindrome` `true` when `word` equals its
 * reverse in Unicode code points, counts one check for `word` and publishes `examples.PalindromeChecked` keyed by
 * `word`. `examples.CountPalindromes{word}` replies how many checks for `word` this instance handled. The counts are
 * in memory, per instance.
 */

import type { App } from 'snodra-messaging';
import {
  CheckPalindrome,
  CountPalindromes,
  now,
  Palindrome,
  PalindromeChecked,
  PalindromeCount,
} from './messages.js';

/** Whether `word` reads the same reversed: the spread iterates code points, not UTF-16 units. */
export function isPalindrome(word: string): boolean {
  return word === [...word].reverse().join('');
}

/** This instance's checks, and the handlers of the toy. */
export class Palindromes {
  private readonly checks = new Map<string, number>();

  constructor(private readonly app: App) {}

  async check(command: { readonly word: string }): Promise<{ word: string; palindrome: boolean }> {
    const palindrome = isPalindrome(command.word);
    // The outbox entry commits on its own (no transaction of the service's is bound): the relay publishes it.
    await this.app.events.publish(PalindromeChecked({ word: command.word, palindrome, at: now() }), {
      key: command.word,
    });
    this.checks.set(command.word, (this.checks.get(command.word) ?? 0) + 1);
    return Palindrome({ word: command.word, palindrome });
  }

  count(query: { readonly word: string }): { word: string; count: number } {
    return PalindromeCount({ word: query.word, count: this.checks.get(query.word) ?? 0 });
  }
}

/**
 * Registers the toy's command and query handlers. Neither is shared, so with the library's default this instance
 * answers its own requests in-process (`/toy/*`; through a hub in the sandbox) and its neighbour's through the hub.
 */
export function registerPalindromes(app: App, palindromes: Palindromes): void {
  app.commandHandler(CheckPalindrome, Palindrome, (command) => palindromes.check(command));
  app.queryHandler(CountPalindromes, PalindromeCount, (query) => palindromes.count(query));
}
