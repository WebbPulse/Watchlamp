/** Props for {@link App}. */
export interface AppProps {
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * The Watchlamp dashboard shell, rendered until its first feature lands.
 *
 * @param props - The API origin the shell is bound to.
 * @returns The page's root element.
 */
export function App({ apiBaseUrl }: AppProps) {
  return (
    <main data-testid="page-dashboard" data-api-base-url={apiBaseUrl}>
      <h1>Watchlamp</h1>
    </main>
  );
}
