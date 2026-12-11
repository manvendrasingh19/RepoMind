import { useMemo, useState } from "react";
import axios from "axios";
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";

import "@xyflow/react/dist/style.css";

import {
  Search,
  Network,
  GitBranch,
  FolderCode,
  LoaderCircle,
  AlertCircle,
  Maximize2,
  X,
  FileCode2,
  ArrowDownToLine,
} from "lucide-react";

import { useRepositories } from "../hooks/useRepositories";
import { useArchitecture } from "../hooks/useArchitecture";

import type { Repository } from "../types/repository";
import type {
  ArchitectureGraph,
  ArchitectureNodeData,
} from "../types/architecture";

type SymbolFlowNode = Node<ArchitectureNodeData, "symbol">;

type RelationFilter =
  | "all"
  | "imports"
  | "calls"
  | "inherits"
  | "implements"
  | "references";

function getKindLabel(kind: string): string {
  return kind.replace("_", " ");
}

function getKindClass(kind: string): string {
  const supported = [
    "module",
    "class",
    "function",
    "method",
    "interface",
    "struct",
    "enum",
  ];

  return supported.includes(kind) ? kind : "other";
}

function SymbolNodeView({
  data,
  selected,
}: NodeProps<SymbolFlowNode>) {
  return (
    <div
      className={`architecture-node kind-${getKindClass(data.kind)} ${
        selected ? "architecture-node-selected" : ""
      }`}
    >
      <Handle type="target" position={Position.Top} />

      <div className="architecture-node-kind">
        {getKindLabel(data.kind)}
      </div>

      <strong>{data.label}</strong>

      <span className="architecture-node-file">
        {data.file_path}
      </span>

      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}

const nodeTypes = {
  symbol: SymbolNodeView,
};

function createFlowNodes(
  graphNodes: ArchitectureGraph["nodes"],
): SymbolFlowNode[] {
  const fileGroups = new Map<string, typeof graphNodes>();

  for (const node of graphNodes) {
    const path = node.data.file_path;
    const group = fileGroups.get(path) ?? [];
    group.push(node);
    fileGroups.set(path, group);
  }

  const groups = [...fileGroups.entries()].sort(([a], [b]) =>
    a.localeCompare(b),
  );

  const laneOffsets = [0, 0, 0, 0];

  const result: SymbolFlowNode[] = [];

  for (const [, group] of groups) {
    const lane = laneOffsets.indexOf(Math.min(...laneOffsets));
    const baseY = laneOffsets[lane];

    const sorted = [...group].sort(
      (a, b) =>
        a.data.start_line - b.data.start_line ||
        a.data.qualified_name.localeCompare(b.data.qualified_name),
    );

    sorted.forEach((item, index) => {
      result.push({
        id: item.id,
        type: "symbol",
        position: {
          x: lane * 430,
          y: baseY + index * 115,
        },
        data: item.data,
      });
    });

    laneOffsets[lane] += Math.max(sorted.length * 115, 190) + 100;
  }

  return result;
}

function createFlowEdges(
  graphEdges: ArchitectureGraph["edges"],
  relationFilter: RelationFilter,
): Edge[] {
  return graphEdges
    .filter(
      (edge) =>
        relationFilter === "all" ||
        edge.relation === relationFilter,
    )
    .map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      type: "smoothstep",
      label: edge.relation,
      animated: edge.relation === "calls",
      markerEnd: {
        type: MarkerType.ArrowClosed,
        color: "#8171b9",
      },
      style: {
        stroke: "#8171b9",
        strokeWidth: 1.35,
      },
      labelStyle: {
        fill: "#b7aacd",
        fontSize: 9,
      },
      labelBgStyle: {
        fill: "#151421",
        fillOpacity: 0.95,
      },
    }));
}

function GraphCanvas({ graph }: { graph: ArchitectureGraph }) {
  const { fitView } = useReactFlow<SymbolFlowNode, Edge>();

  const [search, setSearch] = useState("");
  const [relationFilter, setRelationFilter] =
    useState<RelationFilter>("all");
  const [selectedNodeId, setSelectedNodeId] =
    useState<string | null>(null);

  const baseNodes = useMemo(
    () => createFlowNodes(graph.nodes),
    [graph.nodes],
  );

  const matchingIds = useMemo(() => {
    const query = search.trim().toLowerCase();

    if (!query) return null;

    return new Set(
      baseNodes
        .filter((node) => {
          const data = node.data;

          return [
            data.label,
            data.qualified_name,
            data.file_path,
            data.kind,
            data.language ?? "",
          ]
            .join(" ")
            .toLowerCase()
            .includes(query);
        })
        .map((node) => node.id),
    );
  }, [baseNodes, search]);

  const nodes = useMemo(
    () =>
      baseNodes.map((node) => ({
        ...node,
        style: {
          opacity:
            matchingIds && !matchingIds.has(node.id) ? 0.16 : 1,
        },
      })),
    [baseNodes, matchingIds],
  );

  const edges = useMemo(
    () => createFlowEdges(graph.edges, relationFilter),
    [graph.edges, relationFilter],
  );

  const selectedNode = graph.nodes.find(
    (node) => node.id === selectedNodeId,
  );

  const relatedEdges = useMemo(
    () =>
      selectedNode
        ? graph.edges.filter(
            (edge) =>
              edge.source === selectedNode.id ||
              edge.target === selectedNode.id,
          )
        : [],
    [graph.edges, selectedNode],
  );

  const handleSearch = () => {
    if (!matchingIds || matchingIds.size === 0) return;

    const firstMatch = baseNodes.find((node) =>
      matchingIds.has(node.id),
    );

    if (!firstMatch) return;

    setSelectedNodeId(firstMatch.id);

    void fitView({
      nodes: [{ id: firstMatch.id }],
      duration: 550,
      padding: 0.55,
    });
  };

  const handleFitView = () => {
    void fitView({
      duration: 500,
      padding: 0.2,
    });
  };

  return (
    <div className="architecture-explorer">
      <div className="architecture-toolbar">
        <div className="architecture-search">
          <Search size={16} />

          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") handleSearch();
            }}
            placeholder="Search symbol, function, class or file..."
            aria-label="Search architecture symbols"
          />

          {search && (
            <button
              type="button"
              onClick={() => {
                setSearch("");
                setSelectedNodeId(null);
              }}
              aria-label="Clear search"
            >
              <X size={14} />
            </button>
          )}
        </div>

        <select
          className="architecture-filter"
          value={relationFilter}
          onChange={(event) =>
            setRelationFilter(event.target.value as RelationFilter)
          }
          aria-label="Filter dependency relationship"
        >
          <option value="all">All relationships</option>
          <option value="imports">Imports</option>
          <option value="calls">Calls</option>
          <option value="inherits">Inherits</option>
          <option value="implements">Implements</option>
          <option value="references">References</option>
        </select>

        <button
          className="architecture-tool-button"
          type="button"
          onClick={handleFitView}
          title="Fit graph to screen"
        >
          <Maximize2 size={15} />
          Fit view
        </button>
      </div>

      {graph.truncated && (
        <div className="architecture-warning">
          <AlertCircle size={15} />
          <span>
            Showing {graph.nodes.length} of {graph.total_nodes} symbols.
            Increase graph limits or use search to explore a larger repository.
          </span>
        </div>
      )}

      <div className="architecture-workspace">
        <div className="architecture-flow-container">
          <div className="architecture-flow-stats">
            <span>
              <Network size={13} />
              {graph.total_nodes.toLocaleString()} symbols
            </span>

            <span>
              <GitBranch size={13} />
              {graph.total_edges.toLocaleString()} relationships
            </span>

            <span>
              {nodes.length.toLocaleString()} displayed nodes
            </span>
          </div>

          <div className="architecture-flow">
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodeClick={(_, node) =>
                setSelectedNodeId(node.id)
              }
              onPaneClick={() => setSelectedNodeId(null)}
              fitView
              fitViewOptions={{ padding: 0.2 }}
              minZoom={0.04}
              maxZoom={2}
              defaultEdgeOptions={{ type: "smoothstep" }}
              proOptions={{ hideAttribution: true }}
            >
              <Background
                variant={BackgroundVariant.Dots}
                gap={20}
                size={1}
                color="#333044"
              />

              <Controls />

              <MiniMap
                nodeColor="#8b78c6"
                maskColor="rgba(8, 8, 16, 0.72)"
                className="architecture-minimap"
              />
            </ReactFlow>
          </div>

          <div className="architecture-legend">
            <span><i className="legend-module" /> Module</span>
            <span><i className="legend-class" /> Class</span>
            <span><i className="legend-function" /> Function</span>
            <span><i className="legend-method" /> Method</span>
            <span><i className="legend-interface" /> Interface</span>
          </div>
        </div>

        <aside className="architecture-details">
          {selectedNode ? (
            <>
              <div className="architecture-details-header">
                <div>
                  <span className="architecture-details-eyebrow">
                    SYMBOL DETAILS
                  </span>
                  <h3>{selectedNode.data.label}</h3>
                </div>

                <button
                  type="button"
                  className="icon-button"
                  onClick={() => setSelectedNodeId(null)}
                  aria-label="Close symbol details"
                >
                  <X size={17} />
                </button>
              </div>

              <span
                className={`architecture-kind-badge kind-${getKindClass(
                  selectedNode.data.kind,
                )}`}
              >
                {getKindLabel(selectedNode.data.kind)}
              </span>

              <div className="architecture-detail-group">
                <label>Qualified name</label>
                <p>{selectedNode.data.qualified_name}</p>
              </div>

              <div className="architecture-detail-group">
                <label>Source file</label>
                <p className="architecture-file-path">
                  <FileCode2 size={14} />
                  {selectedNode.data.file_path}
                </p>
              </div>

              <div className="architecture-detail-grid">
                <div>
                  <label>Language</label>
                  <strong>{selectedNode.data.language ?? "Unknown"}</strong>
                </div>

                <div>
                  <label>Lines</label>
                  <strong>
                    {selectedNode.data.start_line}–
                    {selectedNode.data.end_line}
                  </strong>
                </div>
              </div>

              {selectedNode.data.signature && (
                <div className="architecture-detail-group">
                  <label>Signature</label>
                  <pre>{selectedNode.data.signature}</pre>
                </div>
              )}

              {selectedNode.data.docstring && (
                <div className="architecture-detail-group">
                  <label>Documentation</label>
                  <p>{selectedNode.data.docstring}</p>
                </div>
              )}

              <div className="architecture-detail-group">
                <label>
                  Relationships ({relatedEdges.length})
                </label>

                {relatedEdges.length === 0 ? (
                  <p className="architecture-muted">
                    No relationships for this symbol.
                  </p>
                ) : (
                  <div className="architecture-related-list">
                    {relatedEdges.slice(0, 30).map((edge) => {
                      const outgoing = edge.source === selectedNode.id;
                      const relatedId = outgoing
                        ? edge.target
                        : edge.source;

                      const relatedNode = graph.nodes.find(
                        (node) => node.id === relatedId,
                      );

                      return (
                        <div
                          className="architecture-related-item"
                          key={edge.id}
                        >
                          <span>{edge.relation}</span>
                          <strong>
                            {outgoing ? "→ " : "← "}
                            {relatedNode?.data.label ?? "Unknown symbol"}
                          </strong>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="architecture-details-empty">
              <div className="architecture-details-icon">
                <FolderCode size={23} />
              </div>

              <h3>Explore your codebase</h3>

              <p>
                Select any module, class, function, or method in the
                graph to inspect its source information and dependencies.
              </p>

              <div className="architecture-details-hint">
                <ArrowDownToLine size={14} />
                Click a graph node to view details
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

function getApiError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;

    if (typeof detail === "string") return detail;
  }

  return "Unable to load architecture data.";
}

export default function ArchitecturePage() {
  const {
    data: repositories = [],
    isPending: repositoriesPending,
    isError: repositoriesError,
  } = useRepositories();

  const [repositoryId, setRepositoryId] = useState("");

  const effectiveRepositoryId = repositories.some(
    (repository) => repository.id === repositoryId,
  )
    ? repositoryId
    : (
        repositories.find((repository) => repository.active_scan_id) ??
        repositories[0]
      )?.id ?? "";

  const selectedRepository = repositories.find(
    (repository) => repository.id === effectiveRepositoryId,
  );

  const {
    data: graph,
    isPending: graphPending,
    isError: graphError,
    error,
    refetch,
    isFetching,
  } = useArchitecture(effectiveRepositoryId);

  return (
    <div className="architecture-page">
      <section className="architecture-page-heading">
        <div>
          <div className="eyebrow">
            <Network size={14} />
            CODEBASE INTELLIGENCE
          </div>

          <h1>Architecture Explorer<span>.</span></h1>

          <p>
            Explore modules, symbols, and real dependency relationships
            across your repository.
          </p>
        </div>

        <div className="architecture-repository-picker">
          <label htmlFor="architecture-repository">Repository</label>

          <select
            id="architecture-repository"
            value={effectiveRepositoryId}
            onChange={(event) => setRepositoryId(event.target.value)}
            disabled={repositoriesPending || repositories.length === 0}
          >
            {repositories.map((repository: Repository) => (
              <option key={repository.id} value={repository.id}>
                {repository.full_name}
              </option>
            ))}
          </select>
        </div>
      </section>

      {repositoriesPending && (
        <div className="architecture-page-state">
          <LoaderCircle className="status-spinner" size={25} />
          <span>Loading connected repositories...</span>
        </div>
      )}

      {repositoriesError && (
        <div className="architecture-page-state error">
          Unable to load connected repositories.
        </div>
      )}

      {!repositoriesPending &&
        !repositoriesError &&
        repositories.length === 0 && (
          <div className="architecture-page-state">
            <FolderCode size={30} />
            <strong>No repositories connected</strong>
            <span>Connect a GitHub repository before exploring its architecture.</span>
          </div>
        )}

      {selectedRepository && graphPending && (
        <div className="architecture-page-state">
          <LoaderCircle className="status-spinner" size={25} />
          <span>Building architecture graph...</span>
        </div>
      )}

      {selectedRepository && graphError && (
        <div className="architecture-page-state error">
          <AlertCircle size={23} />
          <strong>Unable to load architecture</strong>
          <span>{getApiError(error)}</span>

          <button
            className="architecture-tool-button"
            type="button"
            onClick={() => void refetch()}
          >
            <LoaderCircle size={14} className={isFetching ? "status-spinner" : ""} />
            Retry
          </button>
        </div>
      )}

      {graph && selectedRepository && !graphError && (
        graph.scan_id && graph.nodes.length > 0 ? (
          <div className="architecture-graph-panel">
            <div className="architecture-graph-heading">
              <div>
                <h2>{graph.repository_name}</h2>
                <p>
                  Active snapshot · {graph.commit_sha?.slice(0, 10) ?? "Commit unavailable"}
                </p>
              </div>

              <span className="architecture-ready-label">
                <span className="status-dot" />
                Indexed architecture
              </span>
            </div>

            <ReactFlowProvider>
              <GraphCanvas graph={graph} />
            </ReactFlowProvider>
          </div>
        ) : (
          <div className="architecture-page-state">
            <Network size={30} />
            <strong>No architecture graph available</strong>
            <span>
              This repository does not yet have a successfully indexed
              snapshot containing extracted symbols. Complete indexing first.
            </span>
          </div>
        )
      )}
    </div>
  );
}
