import numpy as np
from PIL import Image


IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def l2norm(x):
    n = np.linalg.norm(x)
    return x if n == 0 else x / n


def preprocess(pil_image):
    if pil_image.mode in ("RGBA", "LA"):
        bg = Image.new("RGBA", pil_image.size, (255, 255, 255, 255))
        bg.alpha_composite(pil_image.convert("RGBA"))
        img = bg.convert("RGB")
    else:
        img = pil_image.convert("RGB")

    side = max(img.size)
    square = Image.new("RGB", (side, side), (255, 255, 255))
    square.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    square = square.resize((518, 518), Image.Resampling.BICUBIC)
    arr = np.asarray(square).astype(np.float32) / 255.0
    arr = (arr - IMAGENET_MEAN) / IMAGENET_STD
    return arr.transpose(2, 0, 1)


class DinoV2Embedder:
    def __init__(self, model_name="facebook/dinov2-base", device="cpu"):
        import torch
        from transformers import AutoModel

        self.torch = torch
        self.device = device
        self.model = AutoModel.from_pretrained(model_name).to(device)
        self.model.eval()

    def embed(self, pil_image):
        arr = preprocess(pil_image)
        x = self.torch.from_numpy(arr).unsqueeze(0).to(self.device)
        with self.torch.no_grad():
            out = self.model(pixel_values=x)
        tokens = out.last_hidden_state[0].detach().cpu().numpy().astype(np.float32)
        cls = l2norm(tokens[0])
        patch_mean = l2norm(tokens[1:].mean(axis=0))
        return l2norm(np.concatenate([cls, patch_mean]).astype(np.float32)).astype(np.float32)


if __name__ == "__main__":
    arr = preprocess(Image.new("RGBA", (20, 10), (0, 0, 0, 0)))
    assert arr.shape == (3, 518, 518)
    print("OK preprocess", arr.shape)
