import { useEffect, useMemo, useRef, useState } from "react";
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
  ChevronDown,
  ChevronRight,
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

interface FileGroupData extends Record<string, unknown> {
  label: string;
  filePath: string;
  language: string;
  symbolCount: number;
  expanded: boolean;
}

type FileGroupFlowNode = Node<FileGroupData, "fileGroup">;
type ArchitectureFlowNode = SymbolFlowNode | FileGroupFlowNode;

type RelationFilter =
  | "all"
  | "imports"
  | "calls"
  | "inherits"
  | "implements"
  | "references";

interface FileGroup {
  filePath: string;
  label: string;
  language: string;
  symbols: ArchitectureGraph["nodes"];
}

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
      <Handle type="target" position={Position.Top} id="top-target" className="architecture-edge-handle" />
      <Handle type="target" position={Position.Right} id="right-target" className="architecture-edge-handle" />
      <Handle type="target" position={Position.Bottom} id="bottom-target" className="architecture-edge-handle" />
      <Handle type="target" position={Position.Left} id="left-target" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Top} id="top-source" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Right} id="right-source" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Bottom} id="bottom-source" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Left} id="left-source" className="architecture-edge-handle" />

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

function FileGroupNodeView({
  data,
  selected,
}: NodeProps<FileGroupFlowNode>) {
  return (
    <div
      className={`architecture-file-node ${
        selected ? "architecture-file-node-selected" : ""
      } ${data.expanded ? "architecture-file-node-expanded" : ""}`}
    >
      <Handle type="target" position={Position.Top} id="top-target" className="architecture-edge-handle" />
      <Handle type="target" position={Position.Right} id="right-target" className="architecture-edge-handle" />
      <Handle type="target" position={Position.Bottom} id="bottom-target" className="architecture-edge-handle" />
      <Handle type="target" position={Position.Left} id="left-target" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Top} id="top-source" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Right} id="right-source" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Bottom} id="bottom-source" className="architecture-edge-handle" />
      <Handle type="source" position={Position.Left} id="left-source" className="architecture-edge-handle" />

      <div className="architecture-file-node-heading">
        <FileCode2 size={15} />
        <span>SOURCE FILE</span>
      </div>

      <strong title={data.filePath}>{data.label}</strong>

      <span className="architecture-file-node-path" title={data.filePath}>
        {data.filePath}
      </span>

      <div className="architecture-file-node-footer">
        <span>{data.symbolCount} symbols</span>
        <span className="architecture-file-expand">
          {data.expanded ? (
            <>
              <ChevronDown size={13} /> Expanded
            </>
          ) : (
            <>
              <ChevronRight size={13} /> Expand
            </>
          )}
        </span>
      </div>

    </div>
  );
}

const nodeTypes = {
  symbol: SymbolNodeView,
  fileGroup: FileGroupNodeView,
};

function createFileGroups(
  graphNodes: ArchitectureGraph["nodes"],
): FileGroup[] {
  const groups = new Map<string, FileGroup>();

  for (const node of graphNodes) {
    const filePath = node.data.file_path;
    let group = groups.get(filePath);

    if (!group) {
      group = {
        filePath,
        label: filePath.split("/").pop() || filePath,
        language: node.data.language ?? "Unknown",
        symbols: [],
      };

      groups.set(filePath, group);
    }

    group.symbols.push(node);
  }

  return [...groups.values()]
    .map((group) => ({
      ...group,
      symbols: [...group.symbols].sort(
        (a, b) =>
          a.data.start_line - b.data.start_line ||
          a.data.qualified_name.localeCompare(b.data.qualified_name),
      ),
    }))
    .sort((a, b) => a.filePath.localeCompare(b.filePath));
}

function createSymbolNodes(
  graphNodes: ArchitectureGraph["nodes"],
): SymbolFlowNode[] {
  return graphNodes.map((item) => ({
    id: item.id,
    type: "symbol",
    position: { x: 0, y: 0 },
    data: item.data,
  }));
}

function getFileNodeId(filePath: string): string {
  return `file:${filePath}`;
}

function createOverviewNodes(
  groups: FileGroup[],
  expandedFiles: Set<string>,
): ArchitectureFlowNode[] {
  const columns = 4;
  const columnWidth = 320;
  const rowHeights = new Map<number, number>();

  groups.forEach((group, index) => {
    const row = Math.floor(index / columns);
    const expandedCount = expandedFiles.has(group.filePath)
      ? group.symbols.length
      : 0;

    const requiredHeight = Math.max(
      210,
      135 + expandedCount * 96,
    );

    rowHeights.set(
      row,
      Math.max(rowHeights.get(row) ?? 0, requiredHeight),
    );
  });

  const rowTops = new Map<number, number>();
  let currentTop = 0;

  for (let row = 0; row < Math.ceil(groups.length / columns); row++) {
    rowTops.set(row, currentTop);
    currentTop += (rowHeights.get(row) ?? 210) + 65;
  }

  const result: ArchitectureFlowNode[] = [];

  groups.forEach((group, index) => {
    const column = index % columns;
    const row = Math.floor(index / columns);
    const x = column * columnWidth;
    const y = rowTops.get(row) ?? 0;
    const expanded = expandedFiles.has(group.filePath);

    result.push({
      id: getFileNodeId(group.filePath),
      type: "fileGroup",
      position: { x, y },
      data: {
        label: group.label,
        filePath: group.filePath,
        language: group.language,
        symbolCount: group.symbols.length,
        expanded,
      },
    });

    if (!expanded) return;

    group.symbols.forEach((symbol, symbolIndex) => {
      result.push({
        id: symbol.id,
        type: "symbol",
        position: {
          x: x + 18,
          y: y + 120 + symbolIndex * 96,
        },
        data: symbol.data,
      });
    });
  });

  return result;
}



function createFileEdges(
  groups: FileGroup[],
  graphEdges: ArchitectureGraph["edges"],
  relationFilter: RelationFilter,
  visibleFlowNodes: ArchitectureFlowNode[],
  expandedFiles: Set<string>,
): Edge[] {
  const symbolPaths = new Map<string, string>();

  for (const group of groups) {
    for (const symbol of group.symbols) {
      symbolPaths.set(symbol.id, group.filePath);
    }
  }

  const visibleNodes = new Map<string, ArchitectureFlowNode>(
    visibleFlowNodes.map((node) => [node.id, node]),
  );

  const createVisibleEdge = (
    id: string,
    sourceId: string,
    targetId: string,
    label: string,
    animated: boolean,
    weight = 1,
  ): Edge | null => {
    const sourceNode = visibleNodes.get(sourceId);
    const targetNode = visibleNodes.get(targetId);

    if (!sourceNode || !targetNode) return null;

    const sourceWidth =
      sourceNode.type === "fileGroup" ? 260 : 215;
    const targetWidth =
      targetNode.type === "fileGroup" ? 260 : 215;

    const dx =
      targetNode.position.x + targetWidth / 2 -
      (sourceNode.position.x + sourceWidth / 2);

    const dy =
      targetNode.position.y + 40 -
      (sourceNode.position.y + 40);

    let sourceSide: string;
    let targetSide: string;

    if (Math.abs(dx) >= Math.abs(dy)) {
      sourceSide = dx >= 0 ? "right" : "left";
      targetSide = dx >= 0 ? "left" : "right";
    } else {
      sourceSide = dy >= 0 ? "bottom" : "top";
      targetSide = dy >= 0 ? "top" : "bottom";
    }

    return {
      id,
      source: sourceId,
      target: targetId,
      sourceHandle: `${sourceSide}-source`,
      targetHandle: `${targetSide}-target`,
      type: "smoothstep",
      label,
      animated,
      markerEnd: {
        type: MarkerType.ArrowClosed,
        color: "#8171b9",
      },
      style: {
        stroke: "#8171b9",
        strokeWidth: Math.min(
          3,
          1.35 + Math.log2(weight + 1) * 0.3,
        ),
      },
      labelStyle: {
        fill: "#b7aacd",
        fontSize: 9,
      },
      labelBgStyle: {
        fill: "#151421",
        fillOpacity: 0.95,
      },
    };
  };

  const collapsedFileEdges = new Map<
    string,
    {
      sourcePath: string;
      targetPath: string;
      relations: Map<string, number>;
    }
  >();

  const symbolEdges: Edge[] = [];

  for (const edge of graphEdges) {
    if (
      relationFilter !== "all" &&
      edge.relation !== relationFilter
    ) {
      continue;
    }

    const sourcePath = symbolPaths.get(edge.source);
    const targetPath = symbolPaths.get(edge.target);

    if (!sourcePath || !targetPath) continue;

    const sourceExpanded = expandedFiles.has(sourcePath);
    const targetExpanded = expandedFiles.has(targetPath);

    // Dependencies inside a collapsed file cannot be shown at
    // symbol level, so omit them until that file is expanded.
    if (
      sourcePath === targetPath &&
      !sourceExpanded
    ) {
      continue;
    }

    // Preserve compact, aggregated connections when both files
    // are collapsed.
    if (!sourceExpanded && !targetExpanded) {
      const key = JSON.stringify([sourcePath, targetPath]);

      let existing = collapsedFileEdges.get(key);

      if (!existing) {
        existing = {
          sourcePath,
          targetPath,
          relations: new Map<string, number>(),
        };

        collapsedFileEdges.set(key, existing);
      }

      existing.relations.set(
        edge.relation,
        (existing.relations.get(edge.relation) ?? 0) + 1,
      );

      continue;
    }

    // An expanded file exposes its actual symbol as the endpoint.
    // A collapsed file continues to use its file card.
    const sourceId = sourceExpanded
      ? edge.source
      : getFileNodeId(sourcePath);

    const targetId = targetExpanded
      ? edge.target
      : getFileNodeId(targetPath);

    const visibleEdge = createVisibleEdge(
      `symbol-edge:${edge.id}`,
      sourceId,
      targetId,
      edge.relation,
      edge.relation === "calls",
    );

    if (visibleEdge) {
      symbolEdges.push(visibleEdge);
    }
  }

  const fileEdges: Edge[] = [];

  for (const [key, item] of collapsedFileEdges) {
    const relationEntries = [...item.relations.entries()].sort(
      ([a], [b]) => a.localeCompare(b),
    );

    const totalCount = relationEntries.reduce(
      (total, [, count]) => total + count,
      0,
    );

    const label = relationEntries
      .map(([relation, count]) =>
        count > 1 ? `${relation} ×${count}` : relation,
      )
      .join(" · ");

    const visibleEdge = createVisibleEdge(
      `file-edge:${key}`,
      getFileNodeId(item.sourcePath),
      getFileNodeId(item.targetPath),
      label,
      item.relations.has("calls"),
      totalCount,
    );

    if (visibleEdge) {
      fileEdges.push(visibleEdge);
    }
  }

  return [...fileEdges, ...symbolEdges];
}

function GraphCanvas({ graph }: { graph: ArchitectureGraph }) {
  const { fitView, setViewport } = useReactFlow<ArchitectureFlowNode, Edge>();

  const [search, setSearch] = useState("");
  const [relationFilter, setRelationFilter] =
    useState<RelationFilter>("all");
  const [selectedNodeId, setSelectedNodeId] =
    useState<string | null>(null);
  const [selectedFilePath, setSelectedFilePath] =
    useState<string | null>(null);
  const [expandedFiles, setExpandedFiles] =
    useState<Set<string>>(() => new Set());

  const symbolNodes = useMemo(
    () => createSymbolNodes(graph.nodes),
    [graph.nodes],
  );

  const fileGroups = useMemo(
    () => createFileGroups(graph.nodes),
    [graph.nodes],
  );

  const fileNodes = useMemo(
    () => createOverviewNodes(fileGroups, expandedFiles),
    [fileGroups, expandedFiles],
  );

  const matchingIds = useMemo(() => {
    const query = search.trim().toLowerCase();

    if (!query) return null;

    return new Set(
      symbolNodes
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
  }, [symbolNodes, search]);

  const matchingPaths = useMemo(() => {
    if (!matchingIds) return null;

    return new Set(
      symbolNodes
        .filter((node) => matchingIds.has(node.id))
        .map((node) => node.data.file_path),
    );
  }, [symbolNodes, matchingIds]);

  const selectedNode = graph.nodes.find(
    (node) => node.id === selectedNodeId,
  );

  const dependencyFocusIds = useMemo(() => {
    if (!selectedNode) return null;

    const ids = new Set<string>([selectedNode.id]);

    for (const edge of graph.edges) {
      if (edge.source === selectedNode.id) {
        ids.add(edge.target);
      } else if (edge.target === selectedNode.id) {
        ids.add(edge.source);
      }
    }

    return ids;
  }, [graph.edges, selectedNode]);

  const dependencyFocusPaths = useMemo(() => {
    if (!dependencyFocusIds) return null;

    return new Set(
      graph.nodes
        .filter((node) => dependencyFocusIds.has(node.id))
        .map((node) => node.data.file_path),
    );
  }, [graph.nodes, dependencyFocusIds]);

  const nodes = useMemo(
    () =>
      fileNodes.map((node) => {
        const matches =
          node.type === "fileGroup"
            ? !matchingPaths ||
              matchingPaths.has(
                (node.data as FileGroupData).filePath,
              )
            : !matchingIds || matchingIds.has(node.id);

        const inDependencyFocus =
          !dependencyFocusIds ||
          (node.type === "fileGroup"
            ? dependencyFocusPaths?.has(
                (node.data as FileGroupData).filePath,
              ) ?? false
            : dependencyFocusIds.has(node.id));

        const opacity =
          matches && inDependencyFocus
            ? 1
            : matches || inDependencyFocus
              ? 0.35
              : 0.12;

        return {
          ...node,
          style: { opacity },
        };
      }),
    [
      fileNodes,
      matchingIds,
      matchingPaths,
      dependencyFocusIds,
      dependencyFocusPaths,
    ],
  );

  const edges = useMemo(() => {
    const visibleEdges = createFileEdges(
      fileGroups,
      graph.edges,
      relationFilter,
      fileNodes,
      expandedFiles,
    );

    if (!selectedNode) return visibleEdges;

    const focusedEdgeIds = new Set(
      graph.edges
        .filter(
          (edge) =>
            edge.source === selectedNode.id ||
            edge.target === selectedNode.id,
        )
        .map((edge) => `symbol-edge:${edge.id}`),
    );

    return visibleEdges.map((edge) => {
      const focused = focusedEdgeIds.has(edge.id);

      return {
        ...edge,
        animated: focused && Boolean(edge.animated),
        style: {
          ...edge.style,
          opacity: focused ? 1 : 0.1,
          stroke: focused ? "#c4b5fd" : "#8171b9",
          strokeWidth: focused ? 2.6 : 1,
        },
        labelStyle: {
          ...edge.labelStyle,
          opacity: focused ? 1 : 0.1,
        },
        labelBgStyle: {
          ...edge.labelBgStyle,
          fillOpacity: focused ? 0.95 : 0.15,
        },
      };
    });
  }, [
    fileGroups,
    graph.edges,
    relationFilter,
    fileNodes,
    expandedFiles,
    selectedNode,
  ]);

  const selectedFile = fileGroups.find(
    (group) => group.filePath === selectedFilePath,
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

  const focusTargetId =
    selectedNodeId ??
    (selectedFilePath ? getFileNodeId(selectedFilePath) : null);

  const previousFocusTargetId = useRef<string | null>(null);

  useEffect(() => {
    if (!focusTargetId) {
      if (previousFocusTargetId.current !== null) {
        void setViewport(
          { x: 20, y: 20, zoom: 0.7 },
          { duration: 550 },
        );
      }

      previousFocusTargetId.current = null;
      return;
    }

    previousFocusTargetId.current = focusTargetId;

    if (!nodes.some((node) => node.id === focusTargetId)) {
      return;
    }

    void fitView({
      nodes: [{ id: focusTargetId }],
      duration: 550,
      padding: 0.5,
    });
  }, [focusTargetId, nodes, fitView, setViewport]);

  const handleSearch = () => {
    if (!matchingIds || matchingIds.size === 0) return;

    const firstMatch = symbolNodes.find((node) =>
      matchingIds.has(node.id),
    );

    if (!firstMatch) return;

    const filePath = firstMatch.data.file_path;

    setExpandedFiles((current) => new Set([...current, filePath]));
    setSelectedFilePath(filePath);
    setSelectedNodeId(firstMatch.id);
  };

  const handleFitView = () => {
    void setViewport(
      { x: 20, y: 20, zoom: 0.7 },
      { duration: 500 },
    );
  };

  const handleNodeClick = (
    node: ArchitectureFlowNode,
  ) => {
    if (node.type === "fileGroup") {
      const filePath = (node.data as FileGroupData).filePath;

      setSelectedNodeId(null);
      setSelectedFilePath(filePath);

      setExpandedFiles((current) => {
        const next = new Set(current);

        if (next.has(filePath)) {
          next.delete(filePath);
        } else {
          next.add(filePath);
        }

        return next;
      });

      return;
    }

    const symbol = node.data as ArchitectureNodeData;

    setSelectedNodeId(node.id);
    setSelectedFilePath(symbol.file_path);
  };

  const handleRelatedSymbolClick = (relatedNodeId: string) => {
    const relatedNode = graph.nodes.find(
      (node) => node.id === relatedNodeId,
    );

    if (!relatedNode) return;

    const filePath = relatedNode.data.file_path;

    setSearch("");
    setExpandedFiles(
      (current) => new Set([...current, filePath]),
    );
    setSelectedFilePath(filePath);
    setSelectedNodeId(relatedNode.id);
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
                setSelectedFilePath(null);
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
              <FileCode2 size={13} />
              {fileGroups.length.toLocaleString()} source files
            </span>

            <span>
              {nodes.length.toLocaleString()} visible items
            </span>
          </div>

          <div className="architecture-flow">
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodeClick={(_, node) =>
                handleNodeClick(node as ArchitectureFlowNode)
              }
              onPaneClick={() => {
                setSelectedNodeId(null);
                setSelectedFilePath(null);
              }}
              defaultViewport={{ x: 20, y: 20, zoom: 0.7 }}
              minZoom={0.12}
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
                nodeColor={(node) =>
                  node.type === "fileGroup" ? "#60a5fa" : "#8b78c6"
                }
                maskColor="rgba(8, 8, 16, 0.72)"
                className="architecture-minimap"
              />
            </ReactFlow>
          </div>

          <div className="architecture-legend">
            <span><i className="legend-file" /> Source file</span>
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
                  onClick={() => {
                    setSelectedNodeId(null);
                    setSelectedFilePath(null);
                  }}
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
                <label>Relationships ({relatedEdges.length})</label>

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

                      if (!relatedNode) {
                        return (
                          <div
                            className="architecture-related-item"
                            key={edge.id}
                          >
                            <span>{edge.relation}</span>
                            <strong>Unknown symbol</strong>
                          </div>
                        );
                      }

                      return (
                        <button
                          type="button"
                          className="architecture-related-item"
                          key={edge.id}
                          onClick={() =>
                            handleRelatedSymbolClick(relatedNode.id)
                          }
                          aria-label={`Open related symbol ${relatedNode.data.label}`}
                          title="Open this related symbol in the graph"
                        >
                          <span>
                            {edge.relation} · {outgoing ? "OUTGOING" : "INCOMING"}
                          </span>
                          <strong>
                            {outgoing ? "→ " : "← "}
                            {relatedNode.data.label}
                            <ChevronRight size={14} />
                          </strong>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          ) : selectedFile ? (
            <>
              <div className="architecture-details-header">
                <div>
                  <span className="architecture-details-eyebrow">
                    FILE OVERVIEW
                  </span>
                  <h3>{selectedFile.label}</h3>
                </div>

                <button
                  type="button"
                  className="icon-button"
                  onClick={() => setSelectedFilePath(null)}
                  aria-label="Close file details"
                >
                  <X size={17} />
                </button>
              </div>

              <span className="architecture-kind-badge kind-module">
                {selectedFile.language}
              </span>

              <div className="architecture-detail-group">
                <label>Source path</label>
                <p className="architecture-file-path">
                  <FileCode2 size={14} />
                  {selectedFile.filePath}
                </p>
              </div>

              <div className="architecture-detail-grid">
                <div>
                  <label>Symbols</label>
                  <strong>{selectedFile.symbols.length}</strong>
                </div>

                <div>
                  <label>Language</label>
                  <strong>{selectedFile.language}</strong>
                </div>
              </div>

              <div className="architecture-detail-group">
                <label>Extracted symbols</label>

                <button
                  type="button"
                  className="architecture-tool-button"
                  onClick={() => {
                    setExpandedFiles((current) => {
                      const next = new Set(current);

                      if (next.has(selectedFile.filePath)) {
                        next.delete(selectedFile.filePath);
                      } else {
                        next.add(selectedFile.filePath);
                      }

                      return next;
                    });
                  }}
                >
                  {expandedFiles.has(selectedFile.filePath)
                    ? "Collapse symbols"
                    : "Expand symbols"}
                </button>

                <div className="architecture-file-symbol-list">
                  {selectedFile.symbols.slice(0, 60).map((symbol) => (
                    <button
                      type="button"
                      className="architecture-file-symbol"
                      key={symbol.id}
                      onClick={() => {
                        setExpandedFiles(
                          (current) =>
                            new Set([...current, selectedFile.filePath]),
                        );
                        setSelectedNodeId(symbol.id);
                      }}
                    >
                      <span>{getKindLabel(symbol.data.kind)}</span>
                      <strong>{symbol.data.label}</strong>
                      <small>Lines {symbol.data.start_line}–{symbol.data.end_line}</small>
                    </button>
                  ))}

                  {selectedFile.symbols.length > 60 && (
                    <p className="architecture-muted">
                      Showing 60 of {selectedFile.symbols.length} symbols.
                      Use search to find a specific symbol.
                    </p>
                  )}
                </div>
              </div>
            </>
          ) : (
            <div className="architecture-details-empty">
              <div className="architecture-details-icon">
                <FolderCode size={23} />
              </div>

              <h3>Explore your codebase</h3>

              <p>
                Start with the source-file overview. Expand a file to see
                its classes and functions, then select a symbol to inspect
                its dependencies.
              </p>

              <div className="architecture-details-hint">
                <ArrowDownToLine size={14} />
                Select a source file to begin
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
