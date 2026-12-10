import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import { readApiBaseUrl } from './config';

const root = document.getElementById('root');

if (root === null) {
  throw new Error('The #root element is missing from index.html.');
}

createRoot(root).render(
  <StrictMode>
    <App apiBaseUrl={readApiBaseUrl(import.meta.env)} />
  </StrictMode>
);
