import pytest

from desk.media.h3_adapter_cli import normalized_pairs

mx = pytest.importorskip("mlx.core")


def test_comfy_translates_names_and_applies_alpha_once():
    source = "diffusion_model.blocks.0.attn.qkv_proj"
    with mx.stream(mx.cpu):
        weights = {
            source + ".lora_A.weight": mx.ones((2, 3)),
            source + ".lora_B.weight": mx.ones((4, 2)),
            source + ".alpha": mx.array(1.0),
        }
        (module, a, b), = normalized_pairs(weights, "comfy", mx)
        assert module == "blocks.0.attn.qkv_proj"
        assert a.shape == (2, 3) and b.tolist() == [[.5, .5]] * 4
        weights["unmapped"] = mx.array(0.0)
        with pytest.raises(ValueError, match="unmapped"):
            list(normalized_pairs(weights, "comfy", mx))


def test_kohya_preserves_block_number_and_respects_explicit_alpha():
    source = "lora_unet_blocks_12_mlp_fc1"
    with mx.stream(mx.cpu):
        weights = {
            source + ".lora_down.weight": mx.ones((2, 3)),
            source + ".lora_up.weight": mx.ones((4, 2)),
            source + ".alpha": mx.array(4.0),
        }
        (module, a, b), = normalized_pairs(weights, "kohya", mx)
        assert module == "blocks.12.mlp.fc1" and b.tolist() == [[2, 2]] * 4
        del weights[source + ".alpha"]
        with pytest.raises(ValueError, match="Missing Kohya LoRA alpha"):
            list(normalized_pairs(weights, "kohya", mx))
