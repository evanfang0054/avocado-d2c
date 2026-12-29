"""CSS variable extraction from boundVariables.

Extension:
  - Extends `_SUPPORTED_PROPS` to cover font/padding/corner/stroke bindings.
  - Adds paint-embedded boundVariables scanning (fills/strokes).
  - `collect_variables` now accepts `var_map` (VariableID → semantic name)
    and `with_fallback` (default True) — emits `var(--name, fallback)` so
    downstream projects without the variable defined still render the
    design-accurate value.

We do NOT emit a `:root` block (KISS). `:root` definitions are the downstream
project's responsibility.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from avocado.model.scene_node import SceneNode
from avocado.model.tree_node import TreeNode
from avocado.parser.style import paint_color_to_css


# Properties we extract from boundVariables → CSS mapping
# Figma property name → (css property name, value extractor)
# Extractors take a SceneNode and return its current value (or None)
def _font_weight_value(scene: SceneNode) -> str | float | None:
    """font-weight has no px unit; normalise to a bare number string."""
    if not scene.text_style or scene.text_style.font_weight is None:
        return None
    weight = float(scene.text_style.font_weight)
    return str(int(weight)) if weight.is_integer() else str(weight)


_SUPPORTED_PROPS: dict[str, tuple[str, callable]] = {
    "cornerRadius": ("border-radius", lambda s: s.corner_radius),
    "itemSpacing": ("gap", lambda s: s.item_spacing),
    "paddingTop": ("padding-top", lambda s: s.padding_top),
    "paddingRight": ("padding-right", lambda s: s.padding_right),
    "paddingBottom": ("padding-bottom", lambda s: s.padding_bottom),
    "paddingLeft": ("padding-left", lambda s: s.padding_left),
    "strokeWeight": ("border-width", lambda s: s.stroke_weight),
    # ── additional supported props ──
    "fontSize": ("font-size", lambda s: s.text_style.font_size if s.text_style else None),
    "fontFamily": ("font-family", lambda s: s.text_style.font_family if s.text_style else None),
    "fontWeight": ("font-weight", _font_weight_value),
    "lineHeight": (
        "line-height",
        lambda s: (
            s.text_style.line_height_px
            if s.text_style and s.text_style.line_height_unit == "PIXELS"
            else None
        ),
    ),
    # width/height not commonly var-bound; skip for KISS
}


@dataclass
class CssVariableCollection:
    """All CSS variables collected from a tree."""

    # var_id (short) → value
    variables: dict[str, str] = field(default_factory=dict)

    # var_id (short) → original full VariableID
    full_ids: dict[str, str] = field(default_factory=dict)

    # Var-map hit tracking: how many bindings matched a var_map entry vs
    # fell back to fig-var-<short>. When var_map is empty, matched=0 and
    # total = number of bindings collected. Lets the caller (cli.py envelope)
    # warn when --var-map loaded 0 mappings so users don't silently get
    # unreadable fig-var-XXX names.
    var_map_matched: int = 0
    var_map_total: int = 0

    def add(self, full_id: str, value: str | float | None) -> str:
        """Add a variable. Returns the short name to use in CSS.

        If value is None, still registers the variable but skips value.
        Returns "--fig-var-<short>" form for CSS reference.
        """
        short = _short_id(full_id)
        self.full_ids[short] = full_id
        if value is not None and short not in self.variables:
            self.variables[short] = _format_value(value)
        return f"var(--{short})"

    def render_root_block(self) -> str:
        """Render `:root { --var-name: value; ... }` block.

        Deprecated (we no longer emit :root) but retained for
        backward compatibility with existing tests.
        """
        if not self.variables:
            return ""
        lines = [":root {"]
        for short, value in sorted(self.variables.items()):
            lines.append(f"  --{short}: {value};")
        lines.append("}")
        return "\n".join(lines) + "\n"


def _short_id(full_id: str) -> str:
    """Convert VariableID:abc123/123:45 → fig-var-123-45 (last segment)."""
    # full_id like "VariableID:9810cffc.../15156:453"
    # → use last "/15156:453" segment, replace : with -
    m = re.search(r"/([^/:]+:[^/:]+)$", full_id)
    if m:
        return f"fig-var-{m.group(1).replace(':', '-')}"
    # fallback: hash
    return f"fig-var-{abs(hash(full_id)) % 100000}"


def _format_value(v: str | float) -> str:
    """Format a value for CSS. Add px suffix to bare numbers when meaningful."""
    if isinstance(v, (int, float)):
        rounded = round(float(v), 2)
        if rounded == int(rounded):
            rounded = int(rounded)
        return f"{rounded}px"
    return str(v)


def collect_variables(
    scene: SceneNode,
    tree: TreeNode,
    var_map: dict[str, str] | None = None,
    with_fallback: bool = True,
    fallback_mode: str = "fig-var",
) -> CssVariableCollection:
    """Walk scene tree parallel to TreeNode tree, collect boundVariables.

    Returns the collection. Side effect: replaces tree.style values with
    `var(--name, fallback)` references where the scene node had a binding.

    Args:
        scene: root SceneNode
        tree: root TreeNode (will be mutated)
        var_map: VariableID → semantic CSS name (without `--`). If a binding's
            id is in var_map, the emitted var() uses the semantic name.
        with_fallback: when True (default), emit `var(--x, fallback)` with
            the node's current value as fallback. When False, emit just
            `var(--x)`.
        fallback_mode: what to emit for a binding whose id is NOT in var_map:
            - ``"literal"`` — keep the node's concrete value (e.g. #faf8f7).
              Readable output; the CLI defaults to this.
            - ``"fig-var"`` — emit ``var(--fig-var-<short>, value)`` so the
              unmapped binding stays visible for adapter debugging.
    """
    if fallback_mode not in ("literal", "fig-var"):
        raise ValueError(f"unknown fallback_mode {fallback_mode!r}")
    collection = CssVariableCollection()
    _collect_recursive(scene, tree, collection, var_map or {}, with_fallback, fallback_mode)
    return collection


def _var_ref(
    full_id: str,
    fallback: str | float | None,
    var_map: dict[str, str],
    with_fallback: bool,
    collection: CssVariableCollection,
    fallback_mode: str = "fig-var",
) -> str:
    """Build a `var(--name, fallback)` string and register the variable."""
    collection.var_map_total += 1
    name = _lookup_var(full_id, var_map)
    if name is not None:
        collection.var_map_matched += 1
        # Register under the name that actually appears in the output, so the
        # collection (and modify_css_var) describes the emitted CSS.
        collection.full_ids[name] = full_id
        if fallback is not None and name not in collection.variables:
            collection.variables[name] = _format_value(fallback)
        if with_fallback and fallback is not None:
            return f"var(--{name}, {_format_value(fallback)})"
        return f"var(--{name})"

    # Unmapped binding. `fig-var` mode emits a readable-for-debugging
    # reference, so the short name is part of the output; `literal` mode keeps
    # the concrete value and the short name is diagnostic only.
    short = _short_id(full_id)
    if fallback_mode == "fig-var":
        collection.full_ids[short] = full_id
        if fallback is not None and short not in collection.variables:
            collection.variables[short] = _format_value(fallback)
        if with_fallback and fallback is not None:
            return f"var(--{short}, {_format_value(fallback)})"
        return f"var(--{short})"

    if fallback is not None:
        return _format_value(fallback)
    # No concrete value available — fall back to the reference form.
    collection.full_ids[short] = full_id
    return f"var(--{short})"


def _lookup_var(full_id: str, var_map: dict[str, str]) -> str | None:
    """Resolve a Figma binding id to a semantic CSS name.

    Figma writes bindings as ``VariableID:<variable-key>/<local-node-id>``.
    The local node id is reshuffled whenever the library variable is
    republished, but the variable key (the part before the first ``/``) is
    stable. Prefer an exact entry, then fall back to the key-only entry so a
    var-map does not rot every time the design library is republished.
    """
    name = var_map.get(full_id)
    if name is not None:
        return name
    key_only = full_id.split("/", 1)[0]
    if key_only != full_id:
        return var_map.get(key_only)
    return None


def _style_matches(style_value: object, expected: str, css_prop: str) -> bool:
    """Whether a node's concrete style value equals the bound variable value.

    ``font-family`` carries a generic fallback (``Cabin, sans-serif``) while
    the variable only stores the family name, so compare the first family.
    """
    text = str(style_value).strip()
    if text == expected:
        return True
    if css_prop == "font-family":
        first = text.split(",", 1)[0].strip().strip("\"'")
        return first == expected.strip().strip("\"'")
    return False


def _collect_recursive(
    scene: SceneNode,
    tree: TreeNode,
    collection: CssVariableCollection,
    var_map: dict[str, str],
    with_fallback: bool,
    fallback_mode: str = "fig-var",
) -> None:
    """Process one node, then recurse into matching children."""
    bv = scene.raw.get("boundVariables") if scene.raw else None
    if bv:
        for figma_prop, var_ref in bv.items():
            if figma_prop not in _SUPPORTED_PROPS:
                continue
            # Text-style bindings (fontSize/fontWeight/fontFamily/lineHeight)
            # arrive as a list of aliases; take the first one.
            if isinstance(var_ref, list):
                var_ref = next(
                    (r for r in var_ref if isinstance(r, dict) and r.get("id")),
                    None,
                )
            if not isinstance(var_ref, dict):
                continue
            full_id = var_ref.get("id")
            if not full_id:
                continue
            css_prop, extractor = _SUPPORTED_PROPS[figma_prop]
            value = extractor(scene)
            # Replace in tree.style IF the corresponding CSS prop is set
            if css_prop in tree.style and value is not None:
                expected = _format_value(value)
                if _style_matches(tree.style[css_prop], expected, css_prop):
                    tree.style[css_prop] = _var_ref(
                        full_id,
                        value,
                        var_map,
                        with_fallback,
                        collection,
                        fallback_mode,
                    )
                else:
                    # Value mismatch — still register the var
                    _var_ref(full_id, value, var_map, False, collection, fallback_mode)
            else:
                _var_ref(full_id, value, var_map, False, collection, fallback_mode)

    # ── paint-embedded boundVariables (fills/strokes color) ──
    _collect_paint_bindings(scene, tree, collection, var_map, with_fallback, fallback_mode)

    # Recurse into children — match by figma_id
    scene_children_by_id = {c.id: c for c in scene.children}
    for child_tree in tree.children:
        scene_child = scene_children_by_id.get(child_tree.figma_id or "")
        if scene_child:
            _collect_recursive(
                scene_child,
                child_tree,
                collection,
                var_map,
                with_fallback,
                fallback_mode,
            )


def _collect_paint_bindings(
    scene: SceneNode,
    tree: TreeNode,
    collection: CssVariableCollection,
    var_map: dict[str, str],
    with_fallback: bool,
    fallback_mode: str = "fig-var",
) -> None:
    """Scan fills/strokes paints for embedded boundVariables.color.

    SOLID fills bound to a variable replace `background-color` (or `color`
    for TEXT nodes, whose first SOLID fill becomes the text colour).
    Bound strokes replace only the colour segment of composite values such
    as `1px solid #cecccc` or `inset 0 0 0 1px #cecccc`, leaving the width
    and style syntax intact.
    """
    # Fills: replace background-color
    solid_fills = [p for p in scene.fills if p.visible and p.type == "SOLID" and p.bound_variables]
    for paint in solid_fills:
        color_binding = paint.bound_variables.get("color") if paint.bound_variables else None
        if not isinstance(color_binding, dict):
            continue
        full_id = color_binding.get("id")
        if not full_id:
            continue
        fallback = paint_color_to_css(paint)
        target = None
        for key in ("background-color", "color"):
            if key in tree.style:
                target = key
                break
        if target is not None and fallback is not None:
            if str(tree.style[target]).strip().lower() == fallback.strip().lower():
                tree.style[target] = _var_ref(
                    full_id,
                    fallback,
                    var_map,
                    with_fallback,
                    collection,
                    fallback_mode,
                )
            else:
                _var_ref(full_id, fallback, var_map, False, collection, fallback_mode)
        else:
            _var_ref(full_id, fallback, var_map, False, collection, fallback_mode)

    # Strokes: replace only the colour segment of composite border/shadow values.
    solid_strokes = [
        p for p in scene.strokes if p.visible and p.type == "SOLID" and p.bound_variables
    ]
    for paint in solid_strokes:
        color_binding = paint.bound_variables.get("color") if paint.bound_variables else None
        if not isinstance(color_binding, dict):
            continue
        full_id = color_binding.get("id")
        if not full_id:
            continue
        fallback = paint_color_to_css(paint)
        if fallback is None:
            _var_ref(full_id, fallback, var_map, False, collection, fallback_mode)
            continue
        replaced = False
        if fallback_mode != "literal" or full_id in var_map or full_id.split("/", 1)[0] in var_map:
            for key, current in list(tree.style.items()):
                if key not in ("border", "border-top", "border-right", "border-bottom", "border-left", "outline", "box-shadow"):
                    continue
                text = str(current)
                if fallback.lower() not in text.lower():
                    continue
                idx = text.lower().index(fallback.lower())
                ref = _var_ref(full_id, fallback, var_map, with_fallback, collection, fallback_mode)
                tree.style[key] = text[:idx] + ref + text[idx + len(fallback):]
                replaced = True
        if not replaced:
            _var_ref(full_id, fallback, var_map, False, collection, fallback_mode)
