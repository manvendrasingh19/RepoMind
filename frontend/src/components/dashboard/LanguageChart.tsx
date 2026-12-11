import {
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell,
  Tooltip,
} from "recharts";

import type { LanguageAnalytics } from "../../types/dashboard";

interface LanguageChartProps {
  languages: LanguageAnalytics[];
  isLoading: boolean;
  isError: boolean;
}

const LANGUAGE_COLORS = [
  "#3B82F6",
  "#A78BFA",
  "#EAB308",
  "#06B6D4",
  "#34D399",
  "#F97316",
  "#EC4899",
  "#64748B",
];

export default function LanguageChart({
  languages,
  isLoading,
  isError,
}: LanguageChartProps) {
  const totalFiles = languages.reduce(
    (total, item) => total + item.file_count,
    0,
  );

  const languageData = languages.map((item, index) => ({
    name: item.language,
    value: item.file_count,
    color: LANGUAGE_COLORS[index % LANGUAGE_COLORS.length],
    percentage:
      totalFiles > 0 ? (item.file_count / totalFiles) * 100 : 0,
  }));

  return (
    <div className="panel">
      <div className="panel-heading">
        <div>
          <h3>Language distribution</h3>
          <p>Successfully parsed files by language</p>
        </div>

        <span className="panel-period">Active snapshots</span>
      </div>

      {isLoading && (
        <div className="language-empty">
          Loading language analytics...
        </div>
      )}

      {isError && (
        <div className="language-empty">
          Unable to load language analytics.
        </div>
      )}

      {!isLoading && !isError && languageData.length === 0 && (
        <div className="language-empty">
          <p>No indexed language data available yet.</p>
          <span>
            Language statistics will appear after successful repository indexing.
          </span>
        </div>
      )}

      {!isLoading && !isError && languageData.length > 0 && (
        <>
          <div className="language-content">
            <div className="language-chart">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={languageData}
                    dataKey="value"
                    nameKey="name"
                    innerRadius={65}
                    outerRadius={91}
                    paddingAngle={4}
                    stroke="none"
                  >
                    {languageData.map((entry) => (
                      <Cell key={entry.name} fill={entry.color} />
                    ))}
                  </Pie>

                  <Tooltip
                    contentStyle={{
                      background: "#18181b",
                      border: "1px solid #333",
                      borderRadius: "10px",
                      color: "#fff",
                    }}
                    formatter={(value) => [`${value ?? 0} files`, "Files"]}
                  />
                </PieChart>
              </ResponsiveContainer>
            </div>

            <div className="language-legend">
              {languageData.map((item) => (
                <div className="legend-item" key={item.name}>
                  <span
                    className="legend-dot"
                    style={{ background: item.color }}
                  />

                  <span className="legend-name">{item.name}</span>

                  <strong>{item.value.toLocaleString()}</strong>
                </div>
              ))}
            </div>
          </div>

          <div className="language-data-footer">
            {totalFiles.toLocaleString()} successfully parsed files
          </div>
        </>
      )}
    </div>
  );
}
