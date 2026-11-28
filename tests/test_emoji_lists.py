"""Message text uses NEW_EMOJI.txt IDs; buttons use BUTTONS_EMOJI.txt IDs."""
from utils import premium_emoji as pe


def test_message_text_uses_new_emoji_file():
    assert 'emoji-id="6107010613748177541"' in pe.tg_emoji("✅")
    assert pe.MESSAGE_CUSTOM_EMOJI_POOLS["⚡"][0] == "6104829625060303030"


def test_buttons_use_buttons_emoji_file():
    assert pe.icon_id_for("✅ Approve") in pe.BUTTON_CUSTOM_EMOJI_POOLS["✅"]
    for label in ("🟣 x", "🐸 x", "🛡 x", "🆔 x", "🏠 x", "❌ x", "⬅️ x", "➡️ x"):
        assert pe.icon_id_for(label), label


def test_button_only_aliases_do_not_change_text():
    assert pe.tg_emoji("🛡").count("6104716946593292801") == 0
