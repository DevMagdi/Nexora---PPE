from typing import Literal, get_args

SourceType = Literal["rtsp", "rtsps", "dvr", "http_mjpeg", "hls", "file", "usb"]
SOURCE_TYPES = get_args(SourceType)
# "dvr" is an RTSP source with a vendor channel path built for it, so it carries the
# same network and credential rules as a plain RTSP camera.
NETWORK_TYPES = {"rtsp", "rtsps", "dvr", "http_mjpeg", "hls"}
HTTP_TYPES = {"http_mjpeg", "hls"}
RTSP_TYPES = {"rtsp", "rtsps", "dvr"}
