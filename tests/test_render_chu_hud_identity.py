"""中二 HUD 玩家名与头像覆盖层契约。"""

from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont


def test_hud_player_name_fullwidth_limit():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        hud_identity,
    )

    assert hud_identity.display_player_name("furina") == "ｆｕｒｉｎａ"
    assert hud_identity.display_player_name("AUTOPLAY") == "ＡＵＴＯＰＬＡＹ"
    assert hud_identity.display_player_name("") == "ＡＵＴＯＰＬＡＹ"
    assert hud_identity.display_player_name("123456789") == "123456789"
    assert hud_identity.display_player_name("小号") == "小号"


def test_hud_identity_preserves_level_and_fallback_avatar():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        hud_identity,
    )

    image = Image.new("RGBA", (1280, 720), (243, 243, 243, 255))
    draw = ImageDraw.Draw(image)
    level_color = (12, 34, 56, 255)
    avatar_color = (210, 30, 40, 255)
    draw.rectangle((100, 68, 145, 88), fill=level_color)
    avatar_box = (313, 61, 365, 112)
    draw.rectangle(avatar_box, fill=avatar_color)
    font = ImageFont.load_default(size=24)

    result = hud_identity.apply_hud_identity(
        image,
        player_name="furina",
        font=font,
        avatar_png=None,
    )

    assert (
        result.crop((100, 68, 146, 89)).tobytes()
        == image.crop((100, 68, 146, 89)).tobytes()
    )
    assert result.crop(avatar_box).tobytes() == image.crop(avatar_box).tobytes()
    assert (
        result.crop((147, 62, 303, 100)).tobytes()
        != image.crop((147, 62, 303, 100)).tobytes()
    )


def test_hud_identity_replaces_avatar_only_for_valid_image():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        hud_identity,
    )

    image = Image.new("RGBA", (1280, 720), (243, 243, 243, 255))
    ImageDraw.Draw(image).rectangle((313, 61, 365, 112), fill=(210, 30, 40, 255))
    font = ImageFont.load_default(size=24)

    invalid = hud_identity.apply_hud_identity(
        image,
        player_name="AUTOPLAY",
        font=font,
        avatar_png=b"not-an-image",
    )
    assert invalid.getpixel((339, 86)) == (210, 30, 40, 255)

    avatar = Image.new("RGBA", (100, 60), (20, 180, 90, 255))
    output = BytesIO()
    avatar.save(output, format="PNG")
    replaced = hud_identity.apply_hud_identity(
        image,
        player_name="AUTOPLAY",
        font=font,
        avatar_png=output.getvalue(),
    )
    assert replaced.getpixel((339, 86)) == (20, 180, 90, 255)
    # 头像必须覆盖 bake 槽位顶部和右侧，而不是只替换中间的角色墨迹。
    assert replaced.getpixel((339, 60)) == (20, 180, 90, 255)
    assert replaced.getpixel((367, 86)) == (20, 180, 90, 255)
    # 绘制必须严格停在右移 1px 后的 56×56 方框 x=312..368、y=57..113 内。
    assert replaced.getpixel((313, 86)) == (20, 180, 90, 255)
    assert replaced.getpixel((311, 86)) == (243, 243, 243, 255)
    assert replaced.getpixel((368, 86)) == (243, 243, 243, 255)
    assert replaced.getpixel((339, 55)) == (243, 243, 243, 255)


def test_hud_player_name_shrinks_before_truncating():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        hud_identity,
    )

    font = ImageFont.load_default(size=24)
    text = hud_identity.display_player_name("AUTOPLAY")
    fitted, shown = hud_identity._fit_font_and_text(font, text, 80)

    assert shown == text
    assert fitted.size < font.size
    assert fitted.getlength(shown) <= 80
