import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import {
  createPendingGate,
  expectNoPlaceholderWhilePending,
} from '@webbpulse/vitest-config/pending';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { STATUS_POLL_INTERVAL_MS } from './query';
import {
  STALE_AFTER_MS,
  StatusPageNotFoundError,
  type StatusDocument,
} from './status';
import { groupComponents } from './grouping';
import { statusFixture } from './fixtures';

const GENERATED_AT = Date.parse('2026-12-09T12:00:00Z');

/**
 * Reads a time five minutes after the fixture was generated.
 *
 * @returns The time, in epoch milliseconds.
 */
function shortlyAfter(): number {
  return GENERATED_AT + 5 * 60_000;
}

/**
 * Renders the app with a document that loads successfully.
 *
 * @returns The rendered app's main element, once the document is shown.
 */
async function renderLoaded(): Promise<HTMLElement> {
  render(
    <App load={() => Promise.resolve(statusFixture())} now={shortlyAfter} />
  );
  await screen.findByTestId('overall-status');
  return screen.getByTestId('page-status');
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  clearPolledQueryCache();
});

describe('App', () => {
  it('renders the heading at once and no loading state before the show delay', () => {
    render(<App load={() => new Promise(() => undefined)} />);

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'System status'
    );
    expect(screen.getByTestId('page-status')).toBeInTheDocument();
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('shows a skeleton once the load outlasts the show delay', async () => {
    render(<App load={() => new Promise(() => undefined)} />);

    const skeleton = await screen.findByRole('status', {
      name: 'Loading status',
    });
    expect(skeleton).toHaveAttribute('aria-busy', 'true');
  });

  it('shows no empty-value text while the document is pending', async () => {
    const gate = createPendingGate<StatusDocument>();

    await expectNoPlaceholderWhilePending(<App load={() => gate.promise} />, {
      pending: gate,
    });
    gate.release(statusFixture());
  });

  it('re-reads the document on the poll interval', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const load = vi.fn(() => Promise.resolve(statusFixture()));
    render(<App load={load} />);
    await screen.findByTestId('overall-status');
    expect(load).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(STATUS_POLL_INTERVAL_MS + 1_000);
    });

    expect(load).toHaveBeenCalledTimes(2);
  });

  it('passes an abort signal to the loader', async () => {
    const load = vi.fn((signal: AbortSignal) => {
      expect(signal).toBeInstanceOf(AbortSignal);
      return Promise.resolve(statusFixture());
    });
    render(<App load={load} />);

    await screen.findByTestId('overall-status');
    expect(load).toHaveBeenCalled();
  });

  it('shows a retrying error when the first load fails', async () => {
    const load = vi
      .fn<(signal: AbortSignal) => Promise<StatusDocument>>()
      .mockRejectedValueOnce(new Error('down'))
      .mockResolvedValue(statusFixture());
    render(<App load={load} now={shortlyAfter} />);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(
      'This status page could not be loaded. Retrying automatically.'
    );
    expect(screen.queryByTestId('not-found')).toBeNull();

    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));

    expect(await screen.findByTestId('overall-status')).toHaveTextContent(
      'Some systems are degraded'
    );
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each([403, 404])(
    'shows a not-found page when status.json answers %i',
    async (code) => {
      render(
        <App
          load={() => Promise.reject(new StatusPageNotFoundError(code))}
          now={shortlyAfter}
        />
      );

      expect(
        await screen.findByRole('heading', {
          level: 1,
          name: 'Status page not found',
        })
      ).toBeInTheDocument();
      expect(screen.getByTestId('not-found')).toHaveTextContent(
        'There is no status page at this address.'
      );
      expect(screen.queryByRole('alert')).toBeNull();
      expect(document.title).toBe('Status page not found');
    }
  );

  it('keeps the last document with a retrying banner when a refresh fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(shortlyAfter());
    const load = vi
      .fn<(signal: AbortSignal) => Promise<StatusDocument>>()
      .mockResolvedValueOnce(statusFixture())
      .mockRejectedValue(new TypeError('Failed to fetch'));
    render(<App load={load} />);
    await screen.findByTestId('overall-status');
    expect(screen.queryByTestId('refresh-failed')).toBeNull();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(STATUS_POLL_INTERVAL_MS + 1_000);
    });
    const banner = await screen.findByTestId('refresh-failed');
    expect(banner).toHaveRole('alert');
    expect(banner).toHaveTextContent(
      "Couldn't load the latest status. Last updated 1 minute ago; retrying."
    );
    expect(screen.getByTestId('overall-status')).toHaveTextContent(
      'Some systems are degraded'
    );
  });

  it('keeps the last document when a refresh answers not found', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(shortlyAfter());
    const load = vi
      .fn<(signal: AbortSignal) => Promise<StatusDocument>>()
      .mockResolvedValueOnce(statusFixture())
      .mockRejectedValue(new StatusPageNotFoundError(404));
    render(<App load={load} />);
    await screen.findByTestId('overall-status');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(STATUS_POLL_INTERVAL_MS + 1_000);
    });

    expect(await screen.findByTestId('refresh-failed')).toBeInTheDocument();
    expect(screen.queryByTestId('not-found')).toBeNull();
  });

  it('warns when the document is older than the stale threshold', async () => {
    render(
      <App
        load={() => Promise.resolve(statusFixture())}
        now={() => GENERATED_AT + STALE_AFTER_MS + 60 * 60_000}
      />
    );

    expect(await screen.findByTestId('stale-status')).toHaveTextContent(
      'This status may be out of date: it was last published 27 hours ago.'
    );
    expect(screen.getByTestId('stale-status')).toHaveRole('status');
    expect(screen.queryByTestId('refresh-failed')).toBeNull();
  });

  it('does not warn at the stale threshold itself', async () => {
    render(
      <App
        load={() => Promise.resolve(statusFixture())}
        now={() => GENERATED_AT + STALE_AFTER_MS}
      />
    );

    await screen.findByTestId('overall-status');
    expect(screen.queryByTestId('stale-status')).toBeNull();
  });

  it('shows no banner for a current document', async () => {
    await renderLoaded();

    expect(screen.queryByTestId('stale-status')).toBeNull();
    expect(screen.queryByTestId('refresh-failed')).toBeNull();
  });

  it('shows the overall status and page title', async () => {
    await renderLoaded();

    expect(screen.getByTestId('overall-status')).toHaveTextContent(
      'Some systems are degraded'
    );
    expect(screen.getByText('Acme status')).toBeInTheDocument();
    expect(document.title).toBe('Acme status');
  });

  it('renders each component with 90 bars and its uptime', async () => {
    await renderLoaded();

    const api = screen.getByTestId('component-mon-api');
    expect(within(api).getAllByRole('listitem')).toHaveLength(90);
    const bars = within(api).getAllByRole('button');
    expect(bars).toHaveLength(90);
    expect(bars[0]).toHaveAccessibleName('2026-09-11: no data');
    expect(bars[0]).toHaveClass('bar-no_data');
    expect(bars[89]).toHaveAccessibleName('2026-12-09: 98.50%');
    expect(bars[89]).toHaveClass('bar-outage');
    expect(api).toHaveTextContent('Degraded');
    expect(api).toHaveTextContent('99.50% uptime over 90 days');
    expect(screen.getByTestId('component-mon-db')).toHaveTextContent(
      'No data uptime over 90 days'
    );
  });

  it('groups components under their group heading', async () => {
    await renderLoaded();

    expect(screen.getByRole('heading', { name: 'Core' })).toBeInTheDocument();
    expect(
      groupComponents(statusFixture().components).map((section) => [
        section.name,
        section.components.map((component) => component.id),
      ])
    ).toEqual([
      ['Core', ['mon-api', 'mon-db']],
      [null, ['mon-web']],
    ]);
  });

  it('renders open incidents with updates and safe Markdown', async () => {
    await renderLoaded();

    const incident = screen.getByTestId('incident-inc-open');
    expect(incident).toHaveTextContent('Elevated API errors');
    expect(incident).toHaveTextContent('Affects API');
    expect(within(incident).getByText('bad deploy').tagName).toBe('STRONG');
    expect(incident).toHaveTextContent('<script>alert(1)</script>');
    expect(incident.querySelector('script')).toBeNull();
    expect(within(incident).getAllByRole('listitem')).toHaveLength(2);
  });

  it('renders maintenance and past incidents', async () => {
    await renderLoaded();

    const window = screen.getByTestId('maintenance-mw-1');
    expect(window).toHaveTextContent('Database upgrade');
    expect(window).toHaveTextContent('In progress');
    expect(window).toHaveTextContent('Affects Database');
    expect(within(window).getByText('database').tagName).toBe('EM');
    expect(screen.getByTestId('incident-inc-old')).toHaveTextContent(
      'Website slow'
    );
  });

  it('says when there are no past incidents', async () => {
    const quiet = statusFixture();
    quiet.incidents = { open: [], recent: [] };
    quiet.maintenance = [];
    render(<App load={() => Promise.resolve(quiet)} now={shortlyAfter} />);

    expect(
      await screen.findByText('No incidents in the last 14 days.')
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'Active incidents' })
    ).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Maintenance' })).toBeNull();
  });
});
