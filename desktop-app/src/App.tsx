import { useEffect, useMemo, useState, type FormEvent } from "react";
import { VaaniApiClient } from "./api/client";
import { discoverSession, savePastedSession } from "./api/session";
import type { SessionInfo } from "./api/types";
import { Button } from "./components/Button";
import { Card } from "./components/Card";
import { Home } from "./screens/Home";
import { Settings } from "./screens/Settings";
import { Dictionary } from "./screens/Dictionary";
import { History } from "./screens/History";
import { About } from "./screens/About";
import "./App.css";

type ScreenId = "home" | "settings" | "dictionary" | "history" | "about";

const SCREENS: Array<{ id: ScreenId; label: string }> = [
  { id: "home", label: "Home" },
  { id: "settings", label: "Settings" },
  { id: "dictionary", label: "Dictionary" },
  { id: "history", label: "History" },
  { id: "about", label: "About" },
];

/** A minimal "paste your session" form for browser-dev mode (no Tauri runtime, no URL query
 * params) -- see src/api/session.ts's own doc comment for the three discovery modes. */
function ConnectForm({ onConnect }: { onConnect: (session: SessionInfo) => void }) {
  const [host, setHost] = useState("127.0.0.1");
  const [port, setPort] = useState("");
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
      <h1 className="vaani-app__title">Vaani</h1>
      <Card title="Connect to the backend">
        <p>
          Could not find a running session automatically. Start <code>python -m vaani serve</code> and
          paste the host/port/token it printed (see <code>session.json</code>).
        </p>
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
  const [activeScreen, setActiveScreen] = useState<ScreenId>("home");

  useEffect(() => {
    void discoverSession().then(setSession);
  }, []);

  const apiClient = useMemo(() => (session ? new VaaniApiClient(session) : null), [session]);

  if (session === undefined) {
    return (
      <main className="vaani-app">
        <h1 className="vaani-app__title">Vaani</h1>
        <p>Connecting...</p>
      </main>
    );
  }

  if (!session || !apiClient) {
    return <ConnectForm onConnect={setSession} />;
  }

  return (
    <div className="vaani-shell">
      <nav className="vaani-shell__nav" aria-label="Screens">
        <h1 className="vaani-shell__title">Vaani</h1>
        <ul className="vaani-shell__nav-list">
          {SCREENS.map((screen) => (
            <li key={screen.id}>
              <button
                type="button"
                className="vaani-shell__nav-button"
                aria-current={activeScreen === screen.id ? "page" : undefined}
                onClick={() => setActiveScreen(screen.id)}
              >
                {screen.label}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <main className="vaani-shell__content">
        {activeScreen === "home" && <Home apiClient={apiClient} session={session} />}
        {activeScreen === "settings" && <Settings apiClient={apiClient} />}
        {activeScreen === "dictionary" && <Dictionary apiClient={apiClient} />}
        {activeScreen === "history" && <History apiClient={apiClient} />}
        {activeScreen === "about" && <About apiClient={apiClient} session={session} />}
      </main>
    </div>
  );
}
