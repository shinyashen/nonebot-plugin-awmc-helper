"""根据规范表物量定位宴谱的 Simai 分轨。"""

from .simai import parse_simai

_BUDDY_LEFT_SUFFIX = 2  # 落雪 buddy 谱面拆分约定：&inote_2 = 1P
_BUDDY_RIGHT_SUFFIX = 102  # &inote_102 = 2P（落雪独创：1p/2p 两张谱面）


def _counts_tuple(counts: dict[str, int]) -> tuple[int, int, int, int, int]:
    """统一取 5 类物量：兼容 simai 解析的小写键与 ChartStats 的大写键。"""
    lower = {key.lower(): value for key, value in counts.items()}

    def get(name: str) -> int:
        return int(counts[name] if name in counts else lower[name.lower()])

    return (get("TAP"), get("HOLD"), get("SLIDE"), get("TOUCH"), get("BREAK"))


def _official_counts_tuple(diff) -> tuple[int, int, int, int, int]:
    return (
        int(diff.tap_num),
        int(diff.hold_num),
        int(diff.slide_num),
        int(diff.touch_num),
        int(diff.break_num),
    )


def _counts_distance(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    return sum(abs(a - b) for a, b in zip(left, right, strict=True))


def pick_utage_suffixes(simai_text: str, utage_diff) -> tuple[int, int | None]:
    """宴谱后缀定位：返回 (1P 后缀, 2P 后缀或 None)。

    普通宴谱只有一张（通常 &inote_2）；buddy 宴谱按落雪约定拆成两张：
    &inote_2 = 1P、&inote_102 = 2P。物量与规范表可能差 1–2（官方计数与
    解析口径差异），按距离最小分配左右；多个候选却对不上时抛错，绝不
    回落成 BASIC（历史 bug：宿主曲的普通谱 &inote_1 被当成宴谱渲染）。
    """
    parsed = parse_simai(simai_text).difficulties
    if not parsed:
        raise ValueError("该宴谱没有可渲染的谱面数据")
    is_buddy = bool(getattr(utage_diff, "is_buddy", False))
    buddy_notes = getattr(utage_diff, "buddy_notes", None) if is_buddy else None
    if is_buddy and buddy_notes is not None:
        left = (
            buddy_notes.left_tap_num,
            buddy_notes.left_hold_num,
            buddy_notes.left_slide_num,
            buddy_notes.left_touch_num,
            buddy_notes.left_break_num,
        )
        right = (
            buddy_notes.right_tap_num,
            buddy_notes.right_hold_num,
            buddy_notes.right_slide_num,
            buddy_notes.right_touch_num,
            buddy_notes.right_break_num,
        )
        ordered = (
            _BUDDY_LEFT_SUFFIX,
            _BUDDY_RIGHT_SUFFIX,
        )
        pair = (
            ordered if ordered[0] in parsed and ordered[1] in parsed else tuple(parsed)
        )
        if len(pair) != 2:
            raise ValueError("该 buddy 宴谱缺少 1P/2P 两张谱面数据")
        candidates = [
            (
                _counts_distance(_counts_tuple(parsed[pair[0]].counts()), left)
                + _counts_distance(_counts_tuple(parsed[pair[1]].counts()), right),
                pair[0],
                pair[1],
            ),
            (
                _counts_distance(_counts_tuple(parsed[pair[1]].counts()), left)
                + _counts_distance(_counts_tuple(parsed[pair[0]].counts()), right),
                pair[1],
                pair[0],
            ),
        ]
        _score, left_suffix, right_suffix = min(candidates)
        return left_suffix, right_suffix

    expect = _official_counts_tuple(utage_diff) if utage_diff is not None else None
    if expect is not None:
        exact = [
            suffix
            for suffix, diff in parsed.items()
            if _counts_tuple(diff.counts()) == expect
        ]
        if len(exact) == 1:
            return exact[0], None
        distances = [
            (_counts_distance(_counts_tuple(diff.counts()), expect), suffix)
            for suffix, diff in parsed.items()
        ]
        best_distance, best_suffix = min(distances)
        if best_distance <= 5:
            return best_suffix, None
    if len(parsed) == 1:
        return next(iter(parsed)), None
    raise ValueError("无法定位该宴谱的谱面（物量与规范表不一致），暂不支持渲染")
