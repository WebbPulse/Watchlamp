import { createStubAuthClient } from '@webbpulse/auth/testing';
import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { createFixtureApi } from '../fixtures/fixtureApi';
import { renderDashboard } from '../test-utils';
import { CONTACT_EMAIL, PUBLIC_LINKS } from './facts';

/**
 * Opens a path with the given session state.
 *
 * @param path - The path to open.
 * @param state - The session's state.
 */
function open(path: string, state: 'signed-out' | 'loading' = 'signed-out') {
  renderDashboard(
    createFixtureApi(),
    path,
    createStubAuthClient<unknown>(state)
  );
}

/** Asserts that the footer links to every public page and the address. */
function expectFooter(): void {
  const footer = screen.getByRole('contentinfo');
  for (const { href, label } of PUBLIC_LINKS) {
    expect(within(footer).getByRole('link', { name: label })).toHaveAttribute(
      'href',
      href
    );
  }
  expect(
    within(footer).getByRole('link', { name: CONTACT_EMAIL })
  ).toHaveAttribute('href', `mailto:${CONTACT_EMAIL}`);
}

/** Asserts that nothing rendered, links included, names a person. */
function expectNoIndividual(): void {
  expect(screen.getByRole('contentinfo')).toHaveTextContent('WebbPulse');
  expect(document.title).not.toMatch(/tyler/i);
  expect(document.body.innerHTML).not.toMatch(/tyler/i);
}

describe('the public pages', () => {
  it.each([
    ['/privacy', 'Privacy Policy'],
    ['/terms', 'Terms of Service'],
    ['/contact', 'Contact'],
  ])('opens %s signed out, with the footer', (path, title) => {
    open(path);

    expect(
      screen.getByRole('heading', { level: 1, name: title })
    ).toBeInTheDocument();
    expect(document.title).toBe(`${title} | Watchlamp`);
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expectFooter();
  });

  it.each(['/privacy', '/terms', '/contact'])(
    'names WebbPulse and no individual on %s',
    (path) => {
      open(path);

      expect(screen.getByRole('article')).toHaveTextContent('WebbPulse');
      expectNoIndividual();
    }
  );

  it('does not wait for the session check', () => {
    open('/privacy', 'loading');

    expect(
      screen.getByRole('heading', { level: 1, name: 'Privacy Policy' })
    ).toBeInTheDocument();
  });

  it('opens for someone signed in', () => {
    renderDashboard(createFixtureApi(), '/terms');

    expect(
      screen.getByRole('heading', { level: 1, name: 'Terms of Service' })
    ).toBeInTheDocument();
  });

  it('names the contracting party and the governing law', () => {
    open('/terms');

    const terms = screen.getByRole('article');
    expect(terms).toHaveTextContent(
      'an agreement between you and WebbPulse (“we”), which runs Watchlamp'
    );
    expect(terms).toHaveTextContent('laws of the State of California');
  });

  it('states how long data is kept and who processes it', () => {
    open('/privacy');

    const policy = screen.getByRole('article');
    expect(policy).toHaveTextContent('Check results: 30 days');
    expect(policy).toHaveTextContent('Amazon Web Services');
    expect(policy).toHaveTextContent('Amazon SES');
  });
});

describe('the sign-in page', () => {
  it('links to the public pages and the contact address', async () => {
    open('/');

    expect(await screen.findByLabelText('Email')).toBeInTheDocument();
    expectFooter();
    expectNoIndividual();
  });
});
