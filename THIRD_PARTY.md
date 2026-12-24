# RC 4 隨附元件及分發注意事項

本機測試用，尚未核准公開分發。主程式授權見 LICENSE。component-inventory.json 記錄可從封裝檔辨識的 Python 與 npm 元資料、已安裝 npm 版本比對及部分二進位檔與字型的 SHA-256。PyInstaller 會合併模組，部分相依元件未保留套件中繼資料，清單不能證明所有授權義務已履行。

* 字型 LXGW WenKai TC、Montserrat、Shippori Mincho 的著作權來自封裝字型，SIL OFL 1.1 文字見 licenses/fonts。來源為 https://github.com/google/fonts/tree/main/ofl 。
* Python、PyQt6、Qt6、stable-ts、Demucs 及 tokenizers 的授權文字放在 licenses。另請檢查 _internal 下各套件的 dist-info/licenses。PyQt6 授權參考 https://www.riverbankcomputing.com/software/pyqt/ 。
* Node.js 授權位於 _internal/node。Remotion 4.0.549 隨附的 LICENSE.md 與 THIRD_PARTY_LICENSES.md 位於 _internal/remotion_renderer/node_modules/remotion。分發前須核對使用者所屬實體、使用情境與分發方式是否符合 https://www.remotion.dev/docs/license 。
* imageio-ffmpeg 內的 FFmpeg 9.0.2 及 Remotion 附帶的 FFmpeg n7.1 都在執行 -L 時自報 GPL。參考 https://ffmpeg.org/legal.html 。公開發布前須核對各版本的建置選項、對應原始碼及提供方式，並確認 Qt、瀏覽器執行檔和其他原生相依項目的通知及來源要求。
* 語音模型另行下載，未將本機模型快取打入 ZIP。模型來源 https://huggingface.co/Systran/faster-whisper-small 。
* 人臉偵測模型 YuNet（assets/cinematic/face_yunet.onnx，SHA-256 8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4）採 MIT 授權，授權文字見同資料夾的 face_yunet.LICENSE.txt。來源為 https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet 。
