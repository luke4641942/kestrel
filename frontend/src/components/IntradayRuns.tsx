import { api } from "../api";
import { useResource } from "../hooks";
import { intradayRunRow } from "../markets";
import { Empty, Panel, Section } from "./ui";

/** Saved intraday runs (kestrel ix-backtest for index CFDs, kestrel ci-backtest for crypto),
 * each deflated against its own pool. Read-only: they start from the CLI, through a frozen
 * note. ``market`` filters by the run's market. */
export function IntradayRuns({ market }: { market?: "indices" | "crypto" }) {
  const runs = useResource(api.intradayRuns, [], undefined, true);
  const list = (runs.data ?? []).filter((r) => !market || r.market === market);
  return (
    <Section
      title="Intraday runs"
      description="Run from the CLI through a frozen note (kestrel ix-backtest, kestrel ci-backtest), on 5-minute candles or hourly bars inside the New York session, after spreads and fees. R is profit over the risk to the first stop. Index runs are compared with being long in the same trade windows; crypto runs with holding the coin at the same exposure. Deflated against each run's own pool."
    >
      <Panel>
        {list.length === 0 ? (
          <Empty title={runs.loading ? "Loading intraday runs" : "No intraday runs yet"}>
            {runs.error ? <p>{runs.error}</p> : !runs.loading && <p>An intraday note runs once it is frozen.</p>}
          </Empty>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Period</th>
                  <th className="num">Trades</th>
                  <th className="num">Total R</th>
                  <th className="num">Profit factor</th>
                  <th className="num">Sharpe</th>
                  <th className="num">Benchmark Sharpe</th>
                  <th className="num">Deflated</th>
                  <th className="num">Max drawdown</th>
                </tr>
              </thead>
              <tbody>
                {list.map((run) => {
                  const r = intradayRunRow(run);
                  return (
                    <tr key={run.id}>
                      <td>
                        {r.instrument} · {r.sides}
                        <div className="small secondary">
                          {run.research ? `${run.research.slug} v${run.research.version}` : "no note"}
                          {run.detail.run ? ` · ${run.detail.run}` : ""}
                        </div>
                      </td>
                      <td className="nw">{r.period}</td>
                      <td className="num">{r.trades}</td>
                      <td className="num">{r.totalR}</td>
                      <td className="num">{r.profitFactor}</td>
                      <td className="num">{r.sharpe}</td>
                      <td className="num nw">{r.benchmark}</td>
                      <td className="num">{r.deflated}</td>
                      <td className="num">{r.drawdown}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </Section>
  );
}
