"""Evidence gate: data-driven leaf components without extracted data keep the plain DOM."""
from __future__ import annotations

from avocado.model.scene_node import SceneNode
from avocado.model.tree_node import TreeNode
from avocado.parser.component import ComponentMapping, apply_component
from avocado.parser.component_extractors import register_extractor


def _instance() -> SceneNode:
    return SceneNode.from_dict(
        {
            "id": "1:1",
            "name": "Accordion",
            "type": "INSTANCE",
            "componentId": "9:15697",
            "visible": True,
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 100, "height": 50},
            "children": [],
        }
    )


def _tree() -> TreeNode:
    return TreeNode(id="1:1", name="Accordion", source_type="INSTANCE", tag_name="div")


def _mapping() -> list[ComponentMapping]:
    return [
        ComponentMapping(
            name="Accordion",
            component="Collapse",
            package="@dragonpass/atom-ui-mobile",
            component_id="9:15697",
            leaf=True,
            dynamic_props={"extractor": "test_gate_items"},
        )
    ]


def test_empty_extraction_keeps_original_dom() -> None:
    register_extractor("test_gate_items", lambda scene, path: {})
    tree = _tree()
    assert apply_component(_instance(), tree, _mapping()) is False
    assert tree.tag_name == "div"
    assert tree.is_component is False
    assert tree.component_package is None
    assert tree.props == {}


def test_extracted_items_apply_component() -> None:
    register_extractor("test_gate_items", lambda scene, path: {"items": [{"key": "1"}]})
    tree = _tree()
    assert apply_component(_instance(), tree, _mapping()) is True
    assert tree.tag_name == "Collapse"
    assert tree.is_component is True
    assert tree.props["items"] == [{"key": "1"}]
    assert tree.children == []
