"""Export the deployed Keras 3 model's weights to eegnet_a01_weights.npz, plus a
layer/shape listing (model_structure.json) for the Keras 2 rebuild.
Run in the training (Keras 3) environment.
"""
import os, json
os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL', '3')
import numpy as np
import tensorflow as tf

ROOT = "D:/Electronic Innovation Environment3"
MODEL_PATH = f"{ROOT}/eegnet_A01_A09_retry10_results/eegnet_a01_models_05_35_retry10/fullrun.keras"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))

model = tf.keras.models.load_model(MODEL_PATH)

# Ordered weight list, same order as set_weights() in the rebuild
weights = model.get_weights()
np.savez(os.path.join(OUT_DIR, "eegnet_a01_weights.npz"),
         **{f"w{i}": w for i, w in enumerate(weights)})

# Layer type / config / weight shapes, checked by rebuild_and_verify.py
layers_info = []
for lyr in model.layers:
    cfg = lyr.get_config()
    keep = {k: cfg.get(k) for k in
            ('filters', 'kernel_size', 'padding', 'use_bias', 'depth_multiplier',
             'pool_size', 'units', 'activation', 'rate', 'depthwise_constraint',
             'kernel_constraint', 'epsilon', 'momentum') if k in cfg}
    layers_info.append({
        "name": lyr.name, "type": type(lyr).__name__,
        "output_shape": [d for d in lyr.output.shape],
        "n_weights": len(lyr.get_weights()),
        "weight_shapes": [list(w.shape) for w in lyr.get_weights()],
        "config": {k: str(v) for k, v in keep.items()},
    })

with open(os.path.join(OUT_DIR, "model_structure.json"), 'w', encoding='utf-8') as f:
    json.dump({"model_path": MODEL_PATH,
               "input_shape": [d for d in model.layers[0].input.shape],
               "output_shape": [d for d in model.layers[-1].output.shape],
               "n_weight_arrays": len(weights),
               "weight_shapes": [list(w.shape) for w in weights],
               "layers": layers_info}, f, indent=2, ensure_ascii=False)

print(f"导出 {len(weights)} 个权重数组 -> eegnet_a01_weights.npz")
print(f"结构清单 -> model_structure.json")
for i, w in enumerate(weights):
    print(f"  w{i}: {w.shape}")
