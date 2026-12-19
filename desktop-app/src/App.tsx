import { useState } from "react";
import { Card } from "./components/Card";
import { StatusPill } from "./components/StatusPill";
import { Button } from "./components/Button";
import type { EngineState } from "./api/types";
import "./App.css";

/**
 * Placeholder shell for 6A: proves the design system renders correctly (fonts, theme tokens,
 * status pill, card, button) and that strict TypeScript + the API types compile together. The
 * real Home/Settings/Dictionary/History/About screens are 6B's job; this is not one of them.
 */
export default function App() {
  const [demoState, setDemoState] = useState<EngineState>("idle");

  return (
    <main className="vaani-app">
      <h1 className="vaani-app__title">Vaani</h1>
      <Card title="Engine">
        <p>
          Status pill and card primitives from the shared design system (<code>src/components</code>
          ), styled with tokens from <code>src/styles/theme.css</code>.
        </p>
        <StatusPill state={demoState} />
        <div className="vaani-app__actions">
          <Button variant="primary" onClick={() => setDemoState("dictating")}>
            Simulate listening
          </Button>
          <Button variant="secondary" onClick={() => setDemoState("idle")}>
            Reset
          </Button>
        </div>
      </Card>
    </main>
  );
}
