import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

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
