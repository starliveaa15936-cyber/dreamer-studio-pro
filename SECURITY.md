# 開源版憑證與發布檢查

## 本機使用

個人模式使用下載者在生成中心輸入的 Gemini API 金鑰，預設不儲存。選擇加密儲存後，Windows DPAPI 會保護本機副本。同一 Windows 帳戶下的程式仍可能解密。若懷疑外洩，請在 Google 撤銷金鑰。

gcloud 專案模式請使用自己的 Google Cloud CLI 登入。AI Studio 在執行時透過 gcloud 取得受 Gemini API 限制的金鑰，Vertex AI 取得短期存取權杖。兩者只送往指定 Google HTTPS 端點，不跟隨重新導向。請勿把個人金鑰放入原始碼、提示詞、專案、截圖、影片或發行包。只執行已審查的程式碼，並確保 PATH 中的 gcloud 來自可信任的安裝目錄。

本機 GenAI 設定與用量歷史位於 %LOCALAPPDATA%\DreamerStudio\GenAI。提示詞和產物屬於私人資料。舊版 Windows 儲存介面使用 DPAPI，新寫入若無法加密就會失敗。舊版 Base64 檔仍相容讀取，應視為明文保管。請勿分享整個工作目錄、設定目錄或 Google Cloud CLI 設定。

YouTube 上傳使用下載者自己在 Google Cloud 建立的桌面用戶端檔案，並由使用者在瀏覽器登入。用戶端資料與登入憑證以 Windows DPAPI 加密，存在 %LOCALAPPDATA%\DreamerStudioPro\secrets.json 的 youtube_sign_in_enc，無法加密時不會儲存。同一 Windows 帳戶下的程式仍可能解密。同一資料夾的 youtube_uploads.sqlite 保存檔案識別碼、影片代碼、頻道代碼和加密的續傳網址。這些資料不進專案、匯出或日誌，只送往 Google HTTPS 端點，不跟隨重新導向。「登出並刪除憑證」會向 Google 撤銷權限並刪除本機憑證。若懷疑外洩，請到 Google 帳戶移除存取權，並在 Google Cloud 刪除該用戶端。請勿把用戶端 JSON 檔放進專案、截圖或發行包。

GitHub 專案不公開時，「檢查版本更新」會執行 PATH 中的 git 讀取版本標籤，使用 git 自己保存的登入。程式不取得也不保存這份登入，不會跳出登入視窗，也不會執行目前資料夾裡的 git。請確保 PATH 中的 git 來自可信任的安裝。

## 提交與打包

在專案根目錄執行以下離線檢查。掃描器只印出類別與位置，不印出匹配內容。

    python -I check_secrets.py --staged
    python -I check_secrets.py --history

第一項掃描 Git 暫存區完整快照。第二項也涵蓋本機可達歷史與未被忽略的工作檔案。Git hooks 不會隨 clone 安裝。可在既有 pre-commit 流程加入第一項指令，非零狀態應停止提交。避免直接覆寫既有 hook。

發布前另行審查新增圖片、壓縮檔、影片、日誌與打包資料。格式匹配無法偵測任意密碼、影像中的文字、所有編碼或第三方備份。若曾公開有效金鑰，應立即停用或輪換、查核用量及清理歷史，僅刪除最新版本不足以阻止使用。請私下回報檔案位置與版本，勿在公開議題貼上金鑰。
