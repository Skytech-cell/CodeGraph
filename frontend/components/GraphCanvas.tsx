'use client';

import { useEffect, useRef, useCallback } from 'react';
import cytoscape from 'cytoscape';
// @ts-expect-error — no types for cytoscape-fcose
import fcose from 'cytoscape-fcose';
import { useGraphStore } from '@/lib/store';
import { subscribeToolbar } from './Toolbar';
import type { GraphNode, GraphEdge } from '@/lib/types';

let fcoseRegistered = false;

if (!fcoseRegistered && typeof window !== 'undefined') {
  cytoscape.use(fcose);
  fcoseRegistered = true;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const CYTOSCAPE_STYLES: any[] = [
  {
    selector: 'node[type="File"]',
    style: {
      'background-color': '#00d4a0',
      'border-color': 'rgba(0, 212, 160, 0.25)',
      'border-width': 2,
      label: 'data(shortLabel)',
      'font-family': 'Geist Mono, monospace',
      'font-size': '10px',
      color: '#f0f0ff',
      'text-valign': 'bottom',
      'text-margin-y': 6,
      width: 28,
      height: 28,
      shape: 'round-rectangle',
    },
  },
  {
    selector: 'node[type="Class"]',
    style: {
      'background-color': '#a78bfa',
      width: 24,
      height: 24,
      shape: 'diamond',
      label: 'data(shortLabel)',
      'font-family': 'Geist Mono, monospace',
      'font-size': '10px',
      color: '#f0f0ff',
      'text-valign': 'bottom',
      'text-margin-y': 6,
    },
  },
  {
    selector: 'node[type="Function"]',
    style: {
      'background-color': '#38bdf8',
      width: 18,
      height: 18,
      shape: 'ellipse',
      label: 'data(shortLabel)',
      'font-family': 'Geist Mono, monospace',
      'font-size': '9px',
      color: '#f0f0ff',
      'text-valign': 'bottom',
      'text-margin-y': 5,
    },
  },
  {
    selector: 'node[type="Module"]',
    style: {
      'background-color': '#fb923c',
      width: 20,
      height: 20,
      shape: 'hexagon',
      label: 'data(shortLabel)',
      'font-family': 'Geist Mono, monospace',
      'font-size': '9px',
      color: '#f0f0ff',
      'text-valign': 'bottom',
      'text-margin-y': 5,
    },
  },
  {
    selector: 'node:selected',
    style: {
      'border-width': 3,
      'border-color': '#5b4dff',
      'border-opacity': 1,
    },
  },
  {
    selector: 'node.highlighted',
    style: { opacity: 1 },
  },
  {
    selector: 'node.dimmed',
    style: { opacity: 0.06 },
  },
  {
    selector: 'node.hover',
    style: {
      'overlay-color': '#5b4dff',
      'overlay-padding': 6,
      'overlay-opacity': 0.15,
    },
  },
  {
    selector: 'edge',
    style: {
      width: 1,
      'line-color': '#2a2a3a',
      'target-arrow-color': '#2a2a3a',
      'target-arrow-shape': 'triangle',
      'arrow-scale': 0.8,
      'curve-style': 'bezier',
      opacity: 0.6,
    },
  },
  {
    selector: 'edge[type="CALLS"]',
    style: {
      'line-color': 'rgba(56, 189, 248, 0.19)',
      'target-arrow-color': '#38bdf8',
      opacity: 0.7,
    },
  },
  {
    selector: 'edge[type="IMPORTS"]',
    style: {
      'line-color': 'rgba(251, 146, 60, 0.19)',
      'target-arrow-color': '#fb923c',
    },
  },
  {
    selector: 'edge[type="DEFINED_IN"]',
    style: {
      'line-color': 'rgba(0, 212, 160, 0.13)',
      'target-arrow-color': '#00d4a0',
    },
  },
  {
    selector: 'edge[type="BELONGS_TO"]',
    style: {
      'line-color': 'rgba(167, 139, 250, 0.13)',
      'target-arrow-color': '#a78bfa',
    },
  },
  {
    selector: 'edge[type="DEPENDS_ON"]',
    style: {
      'line-color': 'rgba(107, 114, 128, 0.25)',
      'target-arrow-color': '#6b7280',
    },
  },
  {
    selector: 'edge[type="INHERITS_FROM"]',
    style: {
      'line-color': 'rgba(244, 114, 182, 0.25)',
      'target-arrow-color': '#f472b6',
    },
  },
  {
    selector: 'edge.highlighted',
    style: { opacity: 1, width: 2 },
  },
  {
    selector: 'edge.dimmed',
    style: { opacity: 0.03 },
  },
];

const LAYOUT_OPTIONS: Record<string, cytoscape.LayoutOptions> = {
  fcose: {
    name: 'fcose',
    // @ts-expect-error — fcose-specific options
    quality: 'default',
    animate: true,
    animationDuration: 600,
    nodeRepulsion: () => 8500,
    idealEdgeLength: () => 120,
    edgeElasticity: () => 0.45,
    gravity: 0.25,
    gravityRange: 3.8,
  },
  cose: {
    name: 'cose',
    animate: true,
    animationDuration: 600,
    idealEdgeLength: 100,
    nodeRepulsion: () => 400000,
  },
  breadthfirst: {
    name: 'breadthfirst',
    animate: true,
    animationDuration: 600,
    directed: true,
    padding: 30,
  },
  concentric: {
    name: 'concentric',
    animate: true,
    animationDuration: 600,
    minNodeSpacing: 50,
  },
};

interface Props {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export default function GraphCanvas({ nodes, edges }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const layoutRef = useRef<any>(null);

  const selectNode = useGraphStore((s) => s.selectNode);
  const hiddenTypes = useGraphStore((s) => s.hiddenTypes);
  const filterStr = useGraphStore((s) => s.filterStr);
  const layout = useGraphStore((s) => s.layout);
  const highlightedNodeIds = useGraphStore(
    (s) => s.highlightedNodeIds
  );

  // Build all graph elements.
  // Filtering is handled separately so hidden types can be restored.
  const buildElements = useCallback(
    (graphNodes: GraphNode[], graphEdges: GraphEdge[]) => {
      const cyNodes = graphNodes.map((node) => ({
        data: { ...node, id: node.id },
      }));

      const nodeIds = new Set(cyNodes.map((node) => node.data.id));

      const cyEdges = graphEdges
        .filter(
          (edge) =>
            nodeIds.has(edge.source) &&
            nodeIds.has(edge.target)
        )
        .map((edge) => ({
          data: { ...edge, id: edge.id },
        }));

      return [...cyNodes, ...cyEdges];
    },
    []
  );

  // Initialize Cytoscape
  useEffect(() => {
    if (!containerRef.current || nodes.length === 0) return;

    const initialLayoutOpts =
      nodes.length > 600
        ? LAYOUT_OPTIONS.cose
        : LAYOUT_OPTIONS.fcose;

    const cy = cytoscape({
      container: containerRef.current,
      elements: buildElements(nodes, edges),
      style: CYTOSCAPE_STYLES,
      layout: { name: 'preset' },
      minZoom: 0.05,
      maxZoom: 5,
      wheelSensitivity: 0.3,
    });

    const runningLayout = cy.layout(initialLayoutOpts);
    layoutRef.current = runningLayout;
    runningLayout.run();

    cyRef.current = cy;

    (window as unknown as Record<string, unknown>)._cyInstance = cy;

    // Node click
    cy.on('tap', 'node', (evt) => {
      const node = evt.target;
      const nodeData = node.data() as GraphNode;

      cy.elements()
        .addClass('dimmed')
        .removeClass('highlighted');

      node
        .closedNeighborhood()
        .addClass('highlighted')
        .removeClass('dimmed');

      selectNode(nodeData);
    });

    // Background click
    cy.on('tap', (evt) => {
      if (evt.target === cy) {
        cy.elements().removeClass('dimmed highlighted');
        selectNode(null);
      }
    });

    // Node hover
    cy.on('mouseover', 'node', (evt) => {
      evt.target.addClass('hover');
    });

    cy.on('mouseout', 'node', (evt) => {
      evt.target.removeClass('hover');
    });

    // Edge hover
    cy.on('mouseover', 'edge', (evt) => {
      evt.target.style({ width: 3, opacity: 1 });
      evt.target.source().style({ 'overlay-opacity': 0.1 });
      evt.target.target().style({ 'overlay-opacity': 0.1 });
    });

    cy.on('mouseout', 'edge', (evt) => {
      evt.target.style({ width: '', opacity: '' });
      evt.target.source().style({ 'overlay-opacity': '' });
      evt.target.target().style({ 'overlay-opacity': '' });
    });

    // Toolbar controls
    const unsubZoomIn = subscribeToolbar('zoom-in', () =>
      cy.animate({ zoom: cy.zoom() * 1.3, duration: 200 })
    );

    const unsubZoomOut = subscribeToolbar('zoom-out', () =>
      cy.animate({ zoom: cy.zoom() * 0.75, duration: 200 })
    );

    const unsubFit = subscribeToolbar('fit', () =>
      cy.animate({
        fit: { eles: cy.elements(':visible'), padding: 40 },
        duration: 300,
      })
    );

    return () => {
      unsubZoomIn();
      unsubZoomOut();
      unsubFit();

      if (layoutRef.current) {
        try {
          layoutRef.current.stop();
        } catch {
          // ignore
        }
        layoutRef.current = null;
      }

      cy.stop(true, true);
      cy.destroy();
      cyRef.current = null;
    };

    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, edges]);

  // Layout switch
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;

    if (layoutRef.current) {
      try {
        layoutRef.current.stop();
      } catch {
        // ignore
      }
    }

    const layoutOpts =
      LAYOUT_OPTIONS[layout] || LAYOUT_OPTIONS.fcose;

    const newLayout = cy.layout(layoutOpts);
    layoutRef.current = newLayout;
    newLayout.run();
  }, [layout]);

  // Combined search and node-type filtering
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;

    const query = filterStr.trim().toLowerCase();

    // Hide all elements first
    cy.elements().style({ display: 'none' });

    // Nodes allowed by the node-type filter
    const allowedNodes = cy.nodes().filter((node) => {
      return !hiddenTypes.has(String(node.data('type')));
    });

    // Matching nodes
    const matchingNodes = query
      ? allowedNodes.filter((node) => {
          const label = String(
            node.data('label') || ''
          ).toLowerCase();

          return label.includes(query);
        })
      : allowedNodes;

    // Include one-hop neighbors when searching
    const visibleNodes = query
      ? matchingNodes.union(
          matchingNodes.neighborhood('node')
        )
      : allowedNodes;

    // Apply node-type filters to neighbors too
    const finalNodes = visibleNodes.filter((node) => {
      return !hiddenTypes.has(String(node.data('type')));
    });

    const visibleIds = new Set(
      finalNodes.map((node) => node.id())
    );

    // Show permitted nodes
    finalNodes.style({ display: 'element' });

    // Show relevant edges only
    cy.edges().forEach((edge) => {
      const sourceId = edge.source().id();
      const targetId = edge.target().id();

      const bothVisible =
        visibleIds.has(sourceId) &&
        visibleIds.has(targetId);

      const connectedToMatch =
  matchingNodes.some((node) => {
    const matchedId = String(node.data('id'));
    return matchedId === sourceId || matchedId === targetId;
  });

      if (
        bothVisible &&
        (!query || connectedToMatch)
      ) {
        edge.style({ display: 'element' });
      }
    });

    // Highlight search matches
    cy.elements().removeClass('highlighted');
    matchingNodes.addClass('highlighted');
  }, [filterStr, hiddenTypes]);

  // Highlight nodes from AI chat answers
  useEffect(() => {
    const cy = cyRef.current;

    if (!cy || highlightedNodeIds.size === 0) return;

    cy.elements()
      .addClass('dimmed')
      .removeClass('highlighted');

    highlightedNodeIds.forEach((id) => {
      const node = cy.getElementById(id);

      if (node.length > 0) {
        node
          .closedNeighborhood()
          .addClass('highlighted')
          .removeClass('dimmed');
      }
    });
  }, [highlightedNodeIds]);

  return (
    <div
      ref={containerRef}
      id="cy"
      className="w-full h-full"
      style={{ background: '#0a0a0f' }}
    />
  );
}

// Expose zoom helper for Toolbar
export function zoomIn(amount = 0.3) {
  // handled via store or ref passed externally
}