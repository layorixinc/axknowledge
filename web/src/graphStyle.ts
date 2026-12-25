import type cytoscape from "cytoscape";

/** Colour tokens shared by the Cytoscape stylesheet and the HTML legend. */
export const COLOR = {
  ink: "#172c39",
  muted: "#617486",
  line: "#9fb3bd",
  faint: "#dce5e9",
  paper: "#ffffff",
  entity: "#f3f6f7",
  teal: "#08796c",
  tealDark: "#055a50",
  tealTint: "#e6f3f1",
  selected: "#c77d00",
  deleted: "#b3392f",
} as const;

/**
 * Node classes: claim | entity, plus root, expanded, more (expanded with unloaded pages),
 * selected, unknown (summary not loaded), deleted (root no longer active).
 * Edge classes: link (explicit directed LINK) | member (claim uses entity).
 */
export const GRAPH_STYLE: cytoscape.StylesheetJson = [
  {
    selector: "node",
    style: {
      label: "data(label)",
      "text-wrap": "wrap",
      "text-max-width": "150px",
      "text-valign": "center",
      "text-halign": "center",
      "font-size": "10px",
      "line-height": 1.3,
      color: COLOR.ink,
      "background-color": COLOR.paper,
      "border-width": 1,
      "border-color": COLOR.line,
      shape: "round-rectangle",
      width: "label",
      height: "label",
      padding: "8px",
    },
  },
  { selector: "node.claim", style: { "border-color": COLOR.teal } },
  {
    selector: "node.claim.expanded",
    style: { "border-width": 2, "background-color": COLOR.tealTint },
  },
  { selector: "node.more", style: { "border-style": "double", "border-width": 4 } },
  {
    selector: "node.root",
    style: {
      "background-color": COLOR.teal,
      "border-color": COLOR.tealDark,
      color: COLOR.paper,
      "font-weight": "bold",
      "font-size": "11px",
    },
  },
  {
    selector: "node.entity",
    style: {
      shape: "round-tag",
      "background-color": COLOR.entity,
      "border-color": COLOR.faint,
      "border-style": "dashed",
      color: COLOR.muted,
      "font-size": "9px",
      padding: "6px",
    },
  },
  {
    selector: "node.entity.expanded",
    style: { "border-color": COLOR.teal, color: COLOR.tealDark },
  },
  { selector: "node.unknown", style: { "border-style": "dotted", color: COLOR.muted } },
  {
    selector: "node.deleted",
    style: { "border-color": COLOR.deleted, "border-style": "dashed", opacity: 0.6 },
  },
  {
    selector: "node.selected",
    style: { "border-color": COLOR.selected, "border-width": 3 },
  },
  {
    selector: "node.hover",
    style: { "background-color": COLOR.tealTint, "border-width": 2 },
  },
  {
    selector: "edge",
    style: {
      width: 1.5,
      "line-color": COLOR.line,
      "curve-style": "bezier",
      label: "data(label)",
      "font-size": "9px",
      color: COLOR.muted,
      "text-background-color": COLOR.paper,
      "text-background-opacity": 1,
      "text-background-padding": "2px",
      "text-rotation": "autorotate",
    },
  },
  {
    selector: "edge.link",
    style: {
      "line-color": COLOR.teal,
      "target-arrow-color": COLOR.teal,
      "target-arrow-shape": "triangle",
      color: COLOR.teal,
      width: 2,
    },
  },
  { selector: "edge.member", style: { "line-style": "dashed" } },
];
