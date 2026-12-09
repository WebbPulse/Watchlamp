import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from './App';
import { groupComponents } from './grouping';
import { statusFixture } from './fixtures';

/**
 * Renders the app with a document that loads successfully.
 *
 * @returns The rendered app's main element, once the document is shown.
 */
async function renderLoaded(): Promise<HTMLElement> {
  render(<App load={() => Promise.resolve(statusFixture())} />);
  await screen.findByTestId('overall-status');
  return screen.getByTestId('page-status');
}

describe('App', () => {
  it('renders the heading and a loading state first', () => {
    render(<App load={() => new Promise(() => undefined)} />);

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'System status'
    );
    expect(screen.getByTestId('page-status')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Loading');
  });

  it('shows an error when the document cannot be loaded', async () => {
    render(<App load={() => Promise.reject(new Error('down'))} />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'could not be loaded'
    );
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
    const bars = within(api).getAllByRole('listitem');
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
    render(<App load={() => Promise.resolve(quiet)} />);

    expect(
      await screen.findByText('No incidents in the last 14 days.')
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'Active incidents' })
    ).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Maintenance' })).toBeNull();
  });
});
