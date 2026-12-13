/** Only allow redirects to paths on this site (prevents open-redirect phishing via ?next=). */
export function safeNext(next: string | null | undefined, fallback: string): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\") || next.startsWith("/api/")) {
    return fallback;
  }
  return next;
}
