"""确认每个命名组在渲染时真正产出对象。不以有没有 id 或画布是否保留组来猜。"""

import pytest

from tavotto.rendercore import svgimport


def view(contents):
    return f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 180 128'>{contents}</svg>"


def test_placements_count_subtrees_once_per_instance_not_per_leaf():
    svg = view(
        "<defs><g id='cell'><circle r='1'/><rect width='2' height='3'/></g>"
        "<g id='row'><use href='#cell'/><use href='#cell' x='8'/></g>"
        "<g id='unreferenced'><circle r='1'/></g></defs>"
        "<g id='field'><use href='#row'/><use href='#row' y='8'/></g>"
        "<g id='key'><use href='#cell' y='20'/></g>"
    )
    named = svgimport.import_svg(svg, names=True)
    assert named["group_instances"] == {"cell": 5, "row": 2, "field": 1, "key": 1}
    ordinary = svgimport.import_svg(svg)
    assert "group_instances" not in ordinary
    assert len(ordinary["objects"]) == len(named["objects"]) == 10


@pytest.mark.parametrize(
    "empty",
    [
        "",
        "<desc>proposed</desc>",
        "<path d='M2 3'/>",
        "<g><circle r='0'/></g>",
        "<circle r='4' display='none'/>",
        "<circle r='4' fill-opacity='0'/>",
        "<rect width='4' height='1' fill='none' stroke='red' stroke-opacity='0'/>",
        "<circle r='3' fill='none' stroke='none'/>",
        "<circle r='4' fill='transparent'/>",
        "<g visibility='hidden'><circle r='3'/></g>",
        "<g opacity='0'><circle r='5'/></g>",
        "<defs><g id='hidden'><rect width='2' height='5'/></g></defs>",
    ],
)
def test_unpainted_groups_do_not_receive_credit(empty):
    svg = view(
        f"<g id='outer'><g id='none'>{empty}</g>"
        "<g id='text'><text x='10' y='8'>label</text></g></g>"
    )
    assert svgimport.import_svg(svg, names=True)["group_instances"] == {"text": 1, "outer": 1}
