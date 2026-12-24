import { Body1, FluentProvider, Title3, makeStyles, tokens } from "@fluentui/react-components";
import type { ReactElement } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { Guard, SessionBar, useAccess } from "./components/Access";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { appTheme } from "./theme";
/* imports */

const SCREENS: { path: string; label: string; element: ReactElement }[] = [
  /* screens */
];

const useStyles = makeStyles({
  shell: { display: "grid", gridTemplateColumns: "minmax(180px, 240px) 1fr", minHeight: "100vh" },
  nav: {
    padding: tokens.spacingHorizontalL,
    backgroundColor: tokens.colorNeutralBackground2,
    borderRight: `${tokens.strokeWidthThin} solid ${tokens.colorNeutralStroke2}`,
    display: "grid",
    gap: tokens.spacingVerticalM,
    alignContent: "start",
  },
  list: { listStyleType: "none", margin: 0, padding: 0, display: "grid", gap: tokens.spacingVerticalS },
  link: { color: tokens.colorBrandForegroundLink },
  main: {
    padding: tokens.spacingHorizontalXXL,
    display: "grid",
    gap: tokens.spacingVerticalL,
    alignContent: "start",
    minWidth: 0,
  },
});

export function App() {
  const styles = useStyles();
  const { canOpen } = useAccess();
  const screens = SCREENS.filter((s) => canOpen(s.path));
  const first = screens[0];
  return (
    <FluentProvider theme={appTheme}>
      <BrowserRouter>
        <div className={styles.shell}>
          <div className={styles.nav}>
            <Title3 as="p">{"/* title */"}</Title3>
            <nav aria-label="Screens">
              <ul className={styles.list}>
                {screens.map((s) => (
                  <li key={s.path}>
                    <NavLink className={styles.link} to={s.path} end>
                      {s.label}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </nav>
            <SessionBar />
          </div>
          <main className={styles.main}>
            <Routes>
              {SCREENS.map((s) => (
                <Route
                  key={s.path}
                  path={s.path}
                  element={
                    <ErrorBoundary key={s.path}>
                      <Guard path={s.path}>{s.element}</Guard>
                    </ErrorBoundary>
                  }
                />
              ))}
              <Route
                path="*"
                element={first ? <Navigate to={first.path} replace /> : <Body1>There is nothing here for you yet.</Body1>}
              />
            </Routes>
          </main>
        </div>
      </BrowserRouter>
    </FluentProvider>
  );
}
