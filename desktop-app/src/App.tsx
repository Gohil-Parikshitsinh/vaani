import { useEffect, useMemo, useState, type FormEvent } from "react";
import { VaaniApiClient } from "./api/client";
import { clearPastedSession, discoverSession, savePastedSession } from "./api/session";
import { ApiError } from "./api/errors";
import type { SessionInfo } from "./api/types";
import { Button } from "./components/Button";
import { Card } from "./components/Card";
import { Home } from "./screens/Home";
import { Settings } from "./screens/Settings";
import { Dictionary } from "./screens/Dictionary";
import { History } from "./screens/History";
import { About } from "./screens/About";
import { Icon, LogoMark, type IconName } from "./components/Icon";
import "./App.css";

type ScreenId = "home" | "settings" | "dictionary" | "history" | "about";

const SCREENS: Array<{ id: ScreenId; label: string; icon: IconName }> = [
  { id: "home", label: "Home", icon: "home" },
  { id: "history", label: "History", icon: "history" },
  { id: "dictionary", label: "Dictionary", icon: "book" },
  { id: "settings", label: "Settings", icon: "settings" },
  { id: "about", label: "About", icon: "info" },
];

/** A minimal "paste your session" form for browser-dev mode (no Tauri runtime, no URL query
 * params) -- see src/api/session.ts's own doc comment for the three discovery modes. */
function ConnectForm({
  onConnect,
  stale,
}: {
  onConnect: (session: SessionInfo) => void;
  stale?: SessionInfo | null;
}) {
  const [host, setHost] = useState(stale?.host ?? "127.0.0.1");
  const [port, setPort] = useState(stale ? String(stale.port) : "");
  const [token, setToken] = useState("");

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const parsedPort = Number(port);
    if (!token.trim() || !Number.isInteger(parsedPort) || parsedPort <= 0) {
      return;
    }
    const session: SessionInfo = { host: host.trim() || "127.0.0.1", port: parsedPort, token: token.trim() };
    savePastedSession(session);
    onConnect(session);
  }

  return (
    <main className="vaani-app vaani-app--connect">
      <div className="vaani-app__brand">
        <LogoMark size={32} />
        <h1 className="vaani-app__title">Vaani</h1>
      </div>
      <Card title="Connect to the backend">
        {stale ? (
          <p role="alert">
            The saved token no longer works. Vaani makes a new token every time{" "}
            <code>python -m vaani serve</code> starts, so paste the port and token it printed this time.
          </p>
        ) : (
          <p>
            Vaani could not find its background service. Start it with <code>python -m vaani serve</code>,
            then paste the port and token it printed.
          </p>
        )}
        <form className="vaani-connect-form" onSubmit={handleSubmit}>
          <label htmlFor="connect-host">Host</label>
          <input id="connect-host" type="text" value={host} onChange={(e) => setHost(e.target.value)} />
          <label htmlFor="connect-port">Port</label>
          <input id="connect-port" type="text" value={port} onChange={(e) => setPort(e.target.value)} />
          <label htmlFor="connect-token">Token</label>
          <input id="connect-token" type="text" value={token} onChange={(e) => setToken(e.target.value)} />
          <Button type="submit" variant="primary">
            Connect
          </Button>
        </form>
      </Card>
    </main>
  );
}

export default function App() {
  const [session, setSession] = useState<SessionInfo | null | undefined>(undefined);
  const [staleSession, setStaleSession] = useState<SessionInfo | null>(null);
  const [activeScreen, setActiveScreen] = useState<ScreenId>("home");

  useEffect(() => {
    let cancelled = false;
    void discoverSession().then(async (found) => {
      if (found) {
        // The backend makes a new token on every launch, so a session saved from an earlier run is
        // rejected with 401. Detect that up front and ask for the new one instead of showing every
        // screen half-broken. Any other failure (backend down, network) keeps the session: the
        // screens show their own "not running" state for that.
        try {
          await new VaaniApiClient(found).status();
        } catch (err) {
          if (err instanceof ApiError && err.status === 401) {
            clearPastedSession();
            if (!cancelled) {
              setStaleSession(found);
              setSession(null);
            }
            return;
          }
        }
      }
      if (!cancelled) setSession(found);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const apiClient = useMemo(() => (session ? new VaaniApiClient(session) : null), [session]);

  if (session === undefined) {
    return (
      <main className="vaani-app">
        <div className="vaani-app__brand">
          <LogoMark size={32} />
          <h1 className="vaani-app__title">Vaani</h1>
        </div>
        <p className="vaani-app__connecting">Connecting...</p>
      </main>
    );
  }

  if (!session || !apiClient) {
    return <ConnectForm onConnect={setSession} stale={staleSession} />;
  }

  return (
    <div className="vaani-shell">
      <nav className="vaani-shell__nav" aria-label="Screens">
        <div className="vaani-shell__brand">
          <LogoMark />
          <span className="vaani-shell__title">Vaani</span>
        </div>
        <ul className="vaani-shell__nav-list">
          {SCREENS.map((screen) => (
            <li key={screen.id} className={screen.id === "about" ? "vaani-shell__nav-item--secondary" : undefined}>
              <button
                type="button"
                className="vaani-shell__nav-button"
                aria-current={activeScreen === screen.id ? "page" : undefined}
                onClick={() => setActiveScreen(screen.id)}
              >
                <Icon name={screen.icon} />
                {screen.label}
              </button>
            </li>
          ))}
        </ul>
        <div className="vaani-shell__privacy">
          <span className="vaani-shell__privacy-title">
            <span className="vaani-shell__privacy-dot" aria-hidden="true" />
            Running offline
          </span>
          Nothing you say leaves this PC.
        </div>
      </nav>
      <main className="vaani-shell__content">
        {activeScreen === "home" && (
          <Home
            apiClient={apiClient}
            session={session}
            onOpenHistory={() => setActiveScreen("history")}
            onOpenSettings={() => setActiveScreen("settings")}
          />
        )}
        {activeScreen === "settings" && <Settings apiClient={apiClient} />}
        {activeScreen === "dictionary" && <Dictionary apiClient={apiClient} />}
        {activeScreen === "history" && <History apiClient={apiClient} />}
        {activeScreen === "about" && <About apiClient={apiClient} session={session} />}
      </main>
    </div>
  );
}
