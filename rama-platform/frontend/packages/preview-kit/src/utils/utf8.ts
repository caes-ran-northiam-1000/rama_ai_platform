/**
 * Returns an end index no greater than `max` that does not split a UTF-8
 * sequence. Cutting at an arbitrary byte can leave a partial character at the
 * end, which decodes as U+FFFD. This drops the partial character instead.
 */
export function utf8SafeEnd(bytes: Uint8Array, max: number): number {
  if (max >= bytes.length) return bytes.length;
  if (max <= 0) return 0;

  // Walk back from the last kept byte to the lead byte of its character
  let lead = max - 1;
  while (lead > 0 && (bytes[lead]! & 0xc0) === 0x80) lead--;

  const first = bytes[lead]!;
  const length =
    first < 0x80 ? 1 : first >= 0xf0 ? 4 : first >= 0xe0 ? 3 : first >= 0xc0 ? 2 : 1;

  // Keep the whole cut if its last character is complete; otherwise cut before it
  return lead + length <= max ? max : lead;
}
