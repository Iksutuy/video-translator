import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";

import { App } from "../src/App";

/**
 * Render the full `<App />` (theme + toast providers, auth gate, shell, routes)
 * inside a MemoryRouter at the given path. Callers stub fetch/EventSource with
 * the helpers in `fixtures.ts`.
 *
 * @param initialPath Initial client route (e.g. `/`, `/history`, `/tasks/task-1`).
 * @returns Testing Library render result plus a configured userEvent instance.
 */
export function renderApp(initialPath = "/") {
  const user = userEvent.setup();
  const view = render(
    <MemoryRouter initialEntries={[initialPath]}>
      <App />
    </MemoryRouter>,
  );
  return { user, ...view };
}

/** Hidden probe exposing the current MemoryRouter location (`pathname + search`). */
export function LocationProbe(): React.JSX.Element {
  const location = useLocation();
  return <span data-testid="location">{`${location.pathname}${location.search}`}</span>;
}

/**
 * Same as {@link renderApp} plus a {@link LocationProbe} so tests can assert
 * URL query updates (settings `?tab=`, preflight navigation).
 *
 * @param initialPath Initial client route.
 * @returns Testing Library render result plus a configured userEvent instance.
 */
export function renderAppWithLocation(initialPath = "/") {
  const user = userEvent.setup();
  const view = render(
    <MemoryRouter initialEntries={[initialPath]}>
      <App />
      <LocationProbe />
    </MemoryRouter>,
  );
  return { user, ...view };
}
