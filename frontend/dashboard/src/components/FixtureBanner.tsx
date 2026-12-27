/**
 * The strip that says a build runs on fixture data rather than an API.
 *
 * @returns The note.
 */
export function FixtureBanner() {
  return (
    <div className="wl-fixture-banner" role="note">
      <strong>Fixture data.</strong> Nothing on these pages comes from a
      Watchlamp API; this build was made with{' '}
      <code>VITE_DATA_SOURCE=fixture</code>.
    </div>
  );
}
