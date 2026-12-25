import sys,os
os.environ['CUDA_VISIBLE_DEVICES']='-1'
from pathlib import Path
A=Path(os.environ['CODMOSS_COMFYUI_ROOT']).resolve()/'ComfyUI/custom_nodes/comfyui_controlnet_aux'
sys.path.insert(0,str(A/'src'))
from custom_controlnet_aux.depth_anything_v2 import DepthAnythingV2Detector,DepthAnythingV2,model_configs
import torch
from PIL import Image,ImageOps
name='depth_anything_v2_vitl.pth'
weights=A/'ckpts/depth-anything/Depth-Anything-V2-Large'/name
with Image.open(sys.argv[1]) as im:
    if im.width*im.height>25000000 or max(im.size)>3*min(im.size):raise ValueError('姿势图过大或过长')
    rgb=ImageOps.exif_transpose(im).convert('RGB');rgb.thumbnail((1600,1600))
model=DepthAnythingV2(**model_configs[name]);model.load_state_dict(torch.load(weights,map_location='cpu',weights_only=True));model.eval()
with torch.inference_mode():out=DepthAnythingV2Detector(model,name)(rgb,detect_resolution=512,output_type='pil')
if out.getchannel(0).getextrema()[1]<2:raise ValueError('深度图异常')
out.save(sys.argv[2])