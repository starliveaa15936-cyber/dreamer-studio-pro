"""FFmpeg filters that make every encoder agree on tagged BT.709, limited-range video.

Without them FFmpeg converts RGB with the BT.601 matrix and leaves the file untagged.
Players and YouTube then assume BT.709 and show shifted colours.
Untagged input is read as BT.601, which is what our older exports contain.
"""

TAG_BT709 = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
TO_BT709 = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p," + TAG_BT709
