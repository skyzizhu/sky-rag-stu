"""FTP UI translations. Resolve the active RAG locale at render time, never at import."""
from src import i18n

LANGS = ("zh-CN", "zh-TW", "en", "ja")

TEXT = {
    "changed_content": (
        "（FTP 来源信息不完整或与下载快照不符，请重新导入）", "（FTP 來源資訊不完整或與下載快照不符，請重新匯入）",
        " (FTP source information is missing or inconsistent. Import again.)", "（FTP の出典情報が不足または不一致です。再度取り込んでください）",
    ),
    "invalid_type": (
        "文档类型请使用 80 个字符以内的普通文本，避开保留值。", "文件類型請使用 80 個字元以內的一般文字，避開保留值。",
        "Use up to 80 plain text characters for the document type. Avoid reserved values.",
        "文書の種類は予約語を避け、80 文字以内のプレーンテキストで入力してください。",
    ),
    "invalid_department": (
        "归属部门无效，请重新选择。", "所屬部門無效，請重新選擇。",
        "Invalid department. Select again.", "所属部署が無効です。選び直してください。",
    ),
    "plugin": ("📂 FTP 文件导入", "📂 FTP 檔案匯入", "📂 FTP file import", "📂 FTP ファイル取り込み"),
    "description": (
        "具有上传权限的用户可配置自己的 FTP / FTPS 站点。保存时验证连接，导入时自动登录，支持批量查重和保留原始路径。",
        "有上傳權限的使用者可設定自己的 FTP / FTPS 站台。儲存時驗證連線，匯入時自動登入，支援批次檢查重複檔案並保留原始路徑。",
        "Users with upload access can add personal FTP or FTPS sites. Connections are verified on save. Imports sign in automatically, check for duplicates and retain source paths.",
        "アップロード権限があれば、個人用の FTP / FTPS サイトを設定できます。保存時に接続を確認し、取り込み時に自動ログインして、重複をチェックし元のパスを保持します。",
    ),
    "permission": (
        "你可以在「FTP 文件导入」中管理自己的站点。安装和卸载插件需要插件管理权限。",
        "請在「FTP 檔案匯入」管理個人站台。安裝和移除外掛需要外掛管理權限。",
        "Manage your sites under FTP file import. Installing or removing plugins requires Plugin Manager access.",
        "「FTP ファイル取り込み」で個人用サイトを管理できます。プラグインの追加と削除には管理権限が必要です。",
    ),
    "source": ("FTP 来源", "FTP 來源", "FTP source", "FTP 取得元"),
    "access": (
        "导入后，文档和来源路径按知识库权限可见。新版本沿用原文档权限。请确认有权共享这些资料。",
        "匯入後，文件和來源路徑依知識庫權限顯示。新版本沿用原文件權限。請確認您有權分享這些資料。",
        "Knowledge base permissions control access to documents and source paths. New versions retain existing permissions. Check that you can share these files.",
        "文書と元のパスはナレッジベースの権限に従って表示されます。新しい版には元の権限が適用されます。共有可能なファイルか確認してください。",
    ),
    "copy": (
        "{name}　同名文件尚未入库，本次另存副本。",
        "{name}　同名檔案尚未匯入，這次將另存副本。",
        "{name} • A file with this name exists outside the index. A separate copy will be saved.",
        "{name}　同名のファイルが未登録のため、別のコピーとして保存します。",
    ),
    "action": ("处理方式", "處理方式", "How to handle this file", "処理方法"),
    "confirm": ("确认导入知识库", "確認匯入知識庫", "Import into knowledge base", "ナレッジベースに取り込む"),
    "mismatch": ("FTP 来源与文件数量不匹配", "FTP 來源與檔案數量不符", "FTP source and file counts do not match.", "FTP 取得元とファイルの数が一致しません。"),
    "sites": ("我的 FTP 站点", "我的 FTP 站台", "My FTP sites", "自分の FTP サイト"),
    "hide": ("收起我的站点", "收合我的站台", "Hide my sites", "サイトを閉じる"),
    "private": (
        "只有当前登录用户能使用这些站点。测试成功后本次会话可直接导入，保存后下次登录也可用。",
        "只有您能使用這些站台。測試成功後即可在本次工作階段匯入，儲存後下次登入也可使用。",
        "Only you can use these sites. Test a connection to use it in this session, or save it for future sign-ins.",
        "このサイトは本人のみ利用できます。接続テスト後は今回のセッションで、保存後は次回以降も利用できます。",
    ),
    "saved": ("已保存的站点", "已儲存的站台", "Saved sites", "保存済みサイト"),
    "new": ("新增站点", "新增站台", "Add site", "サイトを追加"),
    "reload": ("重新加载", "重新載入", "Reload", "再読み込み"),
    "changed": (
        "站点已在其他窗口更改。请点击「重新加载」获取最新配置。",
        "站台已在其他視窗變更。請按「重新載入」取得最新設定。",
        "This site changed in another window. Reload to see the latest settings.",
        "別のウィンドウで設定が変更されました。「再読み込み」で更新してください。",
    ),
    "alias": ("站点别名", "站台別名", "Site alias", "サイト別名"),
    "alias_hint": (
        "与 CC Team FTP 使用相同别名，方便 Agent 定位原件。已保存的别名不可更改。",
        "使用與 CC Team FTP 相同的別名，方便 Agent 找到原始檔。儲存後無法變更別名。",
        "Use the same alias as CC Team FTP so agents can find the originals. Aliases cannot be changed after saving.",
        "Agent が元のファイルを見つけられるよう、CC Team FTP と同じ別名を使ってください。保存後は変更できません。",
    ),
    "protocol": ("协议", "通訊協定", "Protocol", "プロトコル"),
    "ftps": ("FTPS · 显式 TLS", "FTPS · 明確式 TLS", "FTPS · Explicit TLS", "FTPS · 明示的 TLS"),
    "ftps-implicit": ("FTPS · 隐式 TLS", "FTPS · 隱含式 TLS", "FTPS · Implicit TLS", "FTPS · 暗黙的 TLS"),
    "ftp": ("FTP · 明文", "FTP · 明文", "FTP · Unencrypted", "FTP · 暗号化なし"),
    "host": ("主机地址", "主機位址", "Host", "ホスト"),
    "host_hint": ("FTP 主机名或 IP 地址", "FTP 主機名稱或 IP 位址", "FTP hostname or IP address", "ホスト名または IP アドレス"),
    "port": ("端口", "連接埠", "Port", "ポート"),
    "root": ("远程根目录", "遠端根目錄", "Remote root folder", "リモートルート"),
    "encoding": ("文件名编码", "檔名編碼", "Filename encoding", "ファイル名の文字コード"),
    "insecure": (
        "普通 FTP 会明文传输账号、密码和文件。请仅在可信网络使用。",
        "一般 FTP 會以明文傳送帳號、密碼和檔案。請僅在可信任的網路使用。",
        "FTP sends credentials and files in plain text. Use it only on a trusted network.",
        "FTP では認証情報とファイルが平文で送信されます。信頼できるネットワークでのみ使用してください。",
    ),
    "delete": ("删除站点", "刪除站台", "Remove site", "サイトを削除"),
    "remove_question": (
        "确定移除站点 {alias} 吗？仅删除你的连接信息和凭据。FTP 原件和已入库资料都会保留。",
        "確定移除站台 {alias} 嗎？只會刪除您的連線資訊和憑證。FTP 原始檔和已匯入資料都會保留。",
        "Remove {alias}? This deletes your connection details and credentials. FTP originals and imported documents are kept.",
        "{alias} を削除しますか？個人の接続情報と認証情報のみ削除されます。FTP の原本と取り込み済みの文書は残ります。",
    ),
    "remove_yes": ("确认删除", "確認刪除", "Confirm removal", "削除する"),
    "removed": ("已移除站点 {alias}。", "已移除站台 {alias}。", "Removed {alias}.", "{alias} を削除しました。"),
    "cancel": ("取消", "取消", "Cancel", "キャンセル"),
    "fingerprint": (
        "FTPS 证书指纹（SHA-256）",
        "FTPS 憑證指紋（SHA-256）",
        "FTPS certificate fingerprint (SHA-256)",
        "FTPS 証明書のフィンガープリント（SHA-256）",
    ),
    "pin_hint": (
        "留空使用系统信任链，或粘贴已核验的指纹",
        "留空使用系統信任鏈，或貼上已核對的指紋",
        "Leave blank for system trust or paste a verified fingerprint",
        "空欄でシステムの信頼設定を使用、または確認済みの値を貼り付け",
    ),
    "pin_help": (
        "自签名证书可先读取指纹。此步骤不发送账号和密码，请与管理员或已核验的 CC Team FTP 指纹逐位对照。",
        "自簽憑證可先讀取指紋。此步驟不會傳送帳號和密碼，請逐位比對管理員提供或已在 CC Team FTP 核對的指紋。",
        "For self-signed certificates you can read the fingerprint without sending credentials. Compare every digit with a trusted value from your administrator or CC Team FTP.",
        "自己署名証明書の場合、認証情報を送信せずに指紋を取得できます。管理者から入手した値または CC Team FTP で確認済みの値と全桁照合してください。",
    ),
    "inspect": ("读取服务器证书", "讀取伺服器憑證", "Read server certificate", "サーバー証明書を取得"),
    "reading": ("正在读取证书…", "正在讀取憑證…", "Reading certificate…", "証明書を取得中…"),
    "expires": (
        "证书有效期至 {expiry}（UTC）",
        "憑證有效期限至 {expiry}（UTC）",
        "Certificate valid until {expiry} UTC",
        "証明書の有効期限 {expiry}（UTC）",
    ),
    "match": ("与当前站点的证书指纹一致。", "與目前站台的憑證指紋相符。", "Matches the saved certificate fingerprint.", "保存済みの指紋と一致します。"),
    "different": (
        "服务器证书与当前站点的指纹不同。请先联系管理员核实变更。",
        "伺服器憑證與目前站台的指紋不同。請先聯絡管理員確認變更。",
        "The fingerprint has changed. Verify the change with your administrator first.",
        "登録済みの指紋と一致しません。変更を管理者に確認してください。",
    ),
    "verified": (
        "我已通过可信渠道核对上述指纹，确认完全一致",
        "我已透過可信管道核對上述指紋，確認完全一致",
        "I checked the fingerprint against a trusted source and it matches exactly",
        "信頼できる情報源と照合し、指紋が完全に一致することを確認しました",
    ),
    "adopt": ("采用此指纹", "採用此指紋", "Use this fingerprint", "この指紋を使用"),
    "account": ("个人 FTP 账号", "個人 FTP 帳號", "Personal FTP account", "個人用 FTP アカウント"),
    "save_hint": (
        "保存时将重新登录并检查根目录。连接失败时保留原配置。",
        "儲存時將重新登入並檢查根目錄。連線失敗時保留原設定。",
        "Saving checks your login and root folder again. If the check fails, existing settings are kept.",
        "保存時に再ログインし、ルートフォルダーを確認します。失敗した場合は既存の設定を維持します。",
    ),
    "user": ("FTP 用户名", "FTP 使用者名稱", "FTP username", "FTP ユーザー名"),
    "password": ("FTP 密码", "FTP 密碼", "FTP password", "FTP パスワード"),
    "reuse": ("同一账号可留空沿用凭据", "同一帳號可留空沿用密碼", "Leave blank to reuse this account’s password", "同じアカウントなら空欄で再利用"),
    "enter_password": ("请填写密码", "請輸入密碼", "Enter password", "パスワードを入力"),
    "test": ("测试连接", "測試連線", "Test connection", "接続テスト"),
    "save": ("保存站点", "儲存站台", "Save site", "サイトを保存"),
    "checking": ("正在登录并检查根目录…", "正在登入並檢查根目錄…", "Signing in and checking the root folder…", "ログインしてルートを確認中…"),
    "unsaved": ("未保存任何更改。", "未儲存任何變更。", "No changes were saved.", "変更は保存されていません。"),
    "success": (
        "连接成功，已保存个人站点 {alias}。导入时将自动登录。",
        "連線成功，已儲存個人站台 {alias}。匯入時將自動登入。",
        "Connection verified. Saved {alias} for automatic sign-in during imports.",
        "接続を確認し、{alias} を保存しました。取り込み時に自動ログインします。",
    ),
    "trial_ok": (
        "连接成功，根目录可访问。临时连接可用 30 分钟。点击「保存站点」可再次验证并加密保存，无需重复填写密码。",
        "連線成功，可存取根目錄。臨時連線可用 30 分鐘。按「儲存站台」即可重新驗證並加密儲存，無需再次輸入密碼。",
        "Connected. The root folder is accessible for 30 minutes. Save the site to verify again and store encrypted credentials without retyping your password.",
        "接続に成功し、ルートにアクセスできました。30 分間有効です。「サイトを保存」でパスワードを再入力せずに再検証し、暗号化して保存できます。",
    ),
    "discard": ("清除临时连接", "清除臨時連線", "Clear temporary connection", "一時接続を解除"),
    "no_sites": (
        "你还没有个人站点。请在「插件管理 → FTP 文件导入 → 我的 FTP 站点」中测试或保存连接。",
        "您還沒有個人站台。請在「外掛管理 → FTP 檔案匯入 → 我的 FTP 站台」測試或儲存連線。",
        "Test or save a connection in Plugin Manager → FTP file import → My FTP sites.",
        "「プラグイン管理 → FTP ファイル取り込み → 自分の FTP サイト」で接続をテストまたは保存してください。",
    ),
    "invalidated": (
        "站点配置已更改，请重新选择文件。",
        "站台設定已變更，請重新選擇檔案。",
        "Site settings changed. Select files again.",
        "設定が変わりました。ファイルを選び直してください。",
    ),
    "temporary": ("临时连接", "臨時連線", "Temporary connection", "一時接続"),
    "personal": ("个人站点", "個人站台", "Personal site", "個人用サイト"),
    "readonly": ("只读浏览", "唯讀瀏覽", "Read-only", "読み取り専用"),
    "opening": ("正在打开文件夹…", "正在開啟資料夾…", "Opening folder…", "フォルダーを開いています…"),
    "checking_files": ("正在核对所选文件…", "正在核對所選檔案…", "Checking selected files…", "選択したファイルを確認中…"),
    "progress": ("已下载 {done}/{count}", "已下載 {done}/{count}", "Downloaded {done}/{count}", "ダウンロード済み {done}/{count}"),
    "ready": (
        "待导入 · {count} 个文件 · {size} MB",
        "待匯入 · {count} 個檔案 · {size} MB",
        "Ready to import ({count}) · {size} MB",
        "取り込み待ち · {count} 件 · {size} MB",
    ),
    "snapshot": (
        "将导入已下载的文件。更改勾选后需重新下载并查重。",
        "將匯入已下載的檔案。變更選取後需重新下載並檢查重複。",
        "The downloaded files are ready. If you change the selection, download and check again.",
        "ダウンロード済みのファイルを取り込みます。選択を変更したら再度ダウンロードして重複を確認してください。",
    ),
    "cancel_preview": ("取消本次导入", "取消本次匯入", "Cancel import", "取り込みをキャンセル"),
    "expired": (
        "预览已过期，请重新下载并查重。",
        "預覽已過期，請重新下載並檢查重複。",
        "The preview expired. Download and check again.",
        "プレビューの期限が切れました。再度ダウンロードして重複を確認してください。",
    ),
    "failed": ("连接失败，", "連線失敗，", "Connection failed. ", "接続に失敗しました。"),
    "retest": (
        "如账号或密码已变更，请在「插件管理 → 我的 FTP 站点」重新测试并保存。",
        "若帳號或密碼有變更，請至「外掛管理 → 我的 FTP 站台」重新測試並儲存。",
        "If your credentials changed, test and save them in Plugin Manager → My FTP sites.",
        "認証情報を変更した場合は「プラグイン管理 → 自分の FTP サイト」で再テストして保存してください。",
    ),
    "ui.current": ("当前目录", "目前目錄", "Current folder", "現在のフォルダー"),
    "ui.tree": ("目录", "目錄", "Folders", "フォルダー"),
    "ui.menu": ("显示或隐藏目录", "顯示或隱藏目錄", "Show or hide folders", "ツリーの表示切り替え"),
    "ui.back": ("后退", "上一頁", "Back", "戻る"),
    "ui.forward": ("前进", "下一頁", "Forward", "進む"),
    "ui.up": ("上一级", "上一層", "Up one level", "上へ"),
    "ui.refresh": ("刷新当前目录", "重新整理目前目錄", "Refresh folder", "フォルダーを更新"),
    "ui.sample": ("/项目/验收", "/專案/驗收", "/Projects/Review", "/案件/検収"),
    "ui.path": ("站点内路径", "站台內路徑", "Site path", "サイト内のパス"),
    "ui.go": ("前往", "前往", "Go", "移動"),
    "ui.edit": ("输入或粘贴路径", "輸入或貼上路徑", "Enter or paste a path", "パスを入力または貼り付け"),
    "ui.search": ("搜索当前文件夹", "搜尋目前資料夾", "Search this folder", "このフォルダーを検索"),
    "ui.collapse": ("折叠", "收合", "Collapse", "折りたたむ"),
    "ui.expand": ("展开", "展開", "Expand", "展開"),
    "ui.more": ("显示更多", "顯示更多", "Show more", "さらに表示"),
    "ui.limit": ("每批最多 {n} 个文件 · {size}", "每批最多 {n} 個檔案 · {size}", "Up to {n} files · {size}", "最大 {n} 件 · {size}"),
    "ui.capped": ("超出部分未选中。", "超出限制的檔案未選取。", "Files beyond this limit were skipped.", "上限を超えるファイルは選択されませんでした。"),
    "ui.view": ("查看已选文件", "查看已選檔案", "Review selection", "選択内容を確認"),
    "ui.favorites": ("收藏夹", "收藏夾", "Favorites", "お気に入り"),
    "ui.recent": ("最近访问", "最近瀏覽", "Recent folders", "最近のフォルダー"),
    "ui.pin": ("收藏当前目录", "收藏目前目錄", "Add current folder to favorites", "現在のフォルダーを追加"),
    "ui.unpin": ("取消收藏", "取消收藏", "Remove from favorites", "お気に入りから削除"),
    "ui.noPins": ("点路径栏的星标收藏目录", "按路徑列星號收藏目錄", "Use the star to add a folder", "星を押してフォルダーを追加"),
    "ui.noRecent": ("暂无访问记录", "尚無瀏覽記錄", "No recent folders", "履歴はありません"),
    "ui.saving": ("正在保存快捷方式…", "正在儲存捷徑…", "Saving shortcuts…", "ショートカットを保存中…"),
    "ui.allTypes": ("全部类型", "全部類型", "All file types", "すべての形式"),
    "ui.otherTypes": ("其他类型", "其他類型", "Other types", "その他"),
    "ui.allStates": ("全部状态", "全部狀態", "All statuses", "すべての状態"),
    "ui.state": ("入库状态", "匯入狀態", "Ingestion", "登録状況"),
    "ui.indexed": ("已入库", "已匯入", "Indexed", "登録済み"),
    "ui.missing": ("无可见记录", "無可見記錄", "No visible record", "記録なし"),
    "ui.changed": ("疑似更新", "可能有更新", "May have changed", "更新の可能性"),
    "ui.legacy": ("待核对", "待核對", "Needs review", "要確認"),
    "ui.verified": ("内容一致", "內容相符", "Hash match", "内容一致"),
    "ui.running": ("入库中", "匯入中", "In progress", "登録中"),
    "ui.offline": ("暂不可查", "暫時無法查詢", "Unavailable", "確認不可"),
    "ui.hint": ("仅比较可见的有效记录。浏览时按站点、路径、大小和修改时间初判，下载后按哈希核对。", "僅比對可見的有效記錄。依站台、路徑、大小及修改時間初判，下載後再比對雜湊值。", "Only visible active records are checked. Site, path, size and timestamp give an estimate. Downloads are checked by hash.", "閲覧可能な有効レコードのみが対象です。サイト、パス、サイズ、更新日時で推定し、ダウンロード後にハッシュを照合します。"),
    "ui.copy": ("复制路径", "複製路徑", "Copy path", "パスをコピー"),
    "ui.copied": ("路径已复制", "路徑已複製", "Path copied", "コピーしました"),
    "ui.manual": ("请选择并复制路径", "請選取並複製路徑", "Select and copy the path", "パスを選択してコピー"),
    "ui.locate": ("定位文件", "定位檔案", "Show in folder", "場所を表示"),
    "ui.expandView": ("放大浏览器", "放大瀏覽器", "Expand explorer", "拡大表示"),
    "ui.shrinkView": ("还原大小", "還原大小", "Restore size", "元のサイズ"),
    "ui.hideList": ("收起已选文件", "收合已選檔案", "Collapse selection", "選択一覧を閉じる"),
    "ui.reset": ("重置筛选", "重設篩選", "Reset filters", "絞り込みを解除"),
    "ui.pathMissing": ("文件已移动或不可访问，请刷新目录。", "檔案已移動或無法存取，請重新整理目錄。", "File moved or unavailable. Refresh the folder.", "移動済みまたはアクセスできません。更新してください。"),
    "ui.selected": ("已选 {n} 个文件", "已選 {n} 個檔案", "Selected ({n})", "{n} 件選択中"),
    "ui.unknown": ("含未知大小", "含未知大小", "Some sizes unknown", "サイズ不明あり"),
    "ui.clear_all": ("清空选择", "清除選取", "Clear selection", "選択を解除"),
    "ui.clear": ("清空", "清除", "Clear", "解除"),
    "ui.download": ("下载并检查重复", "下載並檢查重複", "Download & check duplicates", "ダウンロードして重複を確認"),
    "ui.downloaded": ("已下载 · 请在下方配置导入", "已下載 · 請在下方設定匯入", "Downloaded · Configure below", "ダウンロード済み · 下で設定"),
    "ui.remove": ("移除", "移除", "Remove", "削除"),
    "ui.review": ("核对完整路径后，可一起下载并查重。", "核對完整路徑後，可一起下載並檢查重複。", "Review the paths before downloading.", "ダウンロード前にパスを確認してください。"),
    "ui.all": ("全选本页可导入文件", "全選本頁可匯入的檔案", "Select all eligible files on this page", "このページの取り込み可能なファイルをすべて選択"),
    "ui.name": ("名称", "名稱", "Name", "名前"),
    "ui.modified": ("修改时间", "修改時間", "Modified", "更新日時"),
    "ui.size": ("大小", "大小", "Size", "サイズ"),
    "ui.sort": ("按{field}排序", "依{field}排序", "Sort by {field}", "{field}で並べ替え"),
    "ui.choose": ("选择", "選取", "Select", "選択"),
    "ui.oversize": ("过大", "過大", "Too large", "容量超過"),
    "ui.unsupported": ("不支持", "不支援", "Unsupported", "対象外"),
    "ui.no_match": ("没有匹配的文件或文件夹", "找不到符合的檔案或資料夾", "No matching files or folders", "一致するファイルやフォルダーがありません"),
    "ui.empty": ("此文件夹为空", "此資料夾是空的", "This folder is empty", "このフォルダーは空です"),
    "ui.unavailable": ("暂时无法读取目录", "暫時無法讀取目錄", "Cannot read this folder", "フォルダーを読み取れません"),
    "ui.connecting": ("正在连接站点…", "正在連線至站台…", "Connecting…", "接続中…"),
    "ui.retry": ("重试", "重試", "Retry", "再試行"),
    "ui.matches": ("匹配", "符合", "Matches", "一致"),
    "ui.counts": (
        "{folders} 个文件夹 · {files} 个文件",
        "{folders} 個資料夾 · {files} 個檔案",
        "Folders {folders} · Files {files}",
        "フォルダー {folders} 件 · ファイル {files} 件",
    ),
    "ui.eligible": ("（可选 {n}）", "（可選 {n}）", " ({n} selectable)", "（選択可 {n} 件）"),
    "ui.prev": ("上一页", "上一頁", "Previous page", "前のページ"),
    "ui.next": ("下一页", "下一頁", "Next page", "次のページ"),
    "ui.changing": ("正在更新选择…", "正在更新選取…", "Updating selection…", "選択を更新中…"),
}


# Static ImportProblem messages stay independent of Streamlit and use zh-CN as the key.
ERRORS = {
    "每个站点最多收藏 50 个目录。": ("每個站台最多收藏 50 個目錄。", "Save up to 50 favorites per site.", "お気に入りはサイトごとに 50 件までです。"),
    "上次访问的目录不可用，已返回根目录。": ("上次瀏覽的目錄無法存取，已回到根目錄。", "Last folder unavailable. Opened the root instead.", "前回のフォルダーを開けないため、ルートに戻りました。"),
    "站点已变更，请重新加载后再操作。": ("站台已變更，請重新載入後再操作。", "Site settings changed. Reload and try again.", "サイト設定が変わりました。再読み込みしてください。"),
    "个人 FTP 凭据无法解密，请联系运维检查 FTP 密钥和备份。": (
        "無法解密個人 FTP 認證資料，請聯絡維運人員檢查金鑰和備份。",
        "Cannot decrypt FTP credentials. Ask support to check the key and backup.",
        "FTP 認証情報を復号できません。管理者に鍵とバックアップの確認を依頼してください。",
    ),
    "请确认当前账号具有上传权限，且 FTP 文件导入插件已安装。": (
        "請確認您有上傳權限且已安裝 FTP 檔案匯入外掛。",
        "Check your upload access and whether FTP file import is installed.",
        "アップロード権限と FTP プラグインのインストール状況を確認してください。",
    ),
    "此协议、主机和端口不在 RAG 服务器允许的 FTP 范围内，请核对地址或联系运维。": (
        "RAG 伺服器不允許此通訊協定、主機和連接埠組合。請核對位址或聯絡管理員。",
        "The RAG server does not allow this protocol, host and port combination. Check the address or contact support.",
        "このプロトコル、ホスト、ポートの組み合わせは許可されていません。アドレスを確認するか管理者に連絡してください。",
    ),
    "无法读写个人 FTP 站点，请检查认证库和密钥目录权限。": (
        "無法讀寫個人站台，請檢查認證資料庫和金鑰目錄權限。",
        "Cannot access personal sites. Check the authentication database and key folder permissions.",
        "個人用サイトにアクセスできません。認証データベースと鍵フォルダーの権限を確認してください。",
    ),
    "临时连接已过期或站点已变更，请在插件管理中重新测试。": (
        "臨時連線已過期或站台已變更。請在外掛管理中重新測試。",
        "The temporary connection expired or the site changed. Test again in Plugin Manager.",
        "一時接続の期限切れ、または設定が変更されました。プラグイン管理で再テストしてください。",
    ),
    "请填写个人 FTP 用户名。": ("請輸入個人 FTP 使用者名稱。", "Enter your FTP username.", "FTP ユーザー名を入力してください。"),
    "请填写 FTP 密码。更换服务器、协议、指纹、编码或账号后需重新输入。": (
        "請輸入 FTP 密碼。變更伺服器、通訊協定、指紋、編碼或帳號後需重新輸入。",
        "Enter the FTP password again after changing the server, protocol, fingerprint, encoding or account.",
        "サーバー、プロトコル、指紋、文字コード、アカウントの変更後は FTP パスワードを再入力してください。",
    ),
    "本人的站点中已有此别名，请选择已有站点进行修改。": (
        "您的站台已使用此別名，請選擇已有站台進行修改。",
        "This alias is already in use. Select that site to edit it.",
        "この別名は使用中です。既存のサイトを選択して編集してください。",
    ),
    "只有 FTPS 站点可以读取证书。": ("只有 FTPS 站台能讀取憑證。", "Certificates are available only for FTPS sites.", "証明書を取得できるのは FTPS のみです。"),
    "无法读取有效证书。请检查主机、端口、TLS 模式、证书有效期及证书校验依赖。": (
        "無法讀取有效憑證。請檢查主機、連接埠、TLS 模式、憑證效期及驗證套件。",
        "Cannot read a valid certificate. Check the host, port, TLS mode, expiry and verification libraries.",
        "有効な証明書を取得できません。ホスト、ポート、TLS モード、有効期限、検証ライブラリを確認してください。",
    ),
    "请输入以 / 开头的站点内目录。": ("請輸入以 / 開頭的站台內目錄。", "Enter a site path beginning with /.", "サイト内のパスを / から入力してください。"),
    "目录包含无效名称或层级过深，请从站点根目录逐级选择。": (
        "目錄名稱無效或層級過深。請從根目錄逐層選取。",
        "Invalid folder name or too many levels. Browse from the root folder.",
        "フォルダー名が無効か階層が深すぎます。ルートから順に選んでください。",
    ),
    "站点别名请使用 1 至 64 个汉字、字母、数字、点、下划线或短横线。": (
        "站台別名限 1 至 64 個中文字、字母、數字、點、底線或連字號。",
        "Use 1–64 letters, digits, periods, underscores or hyphens for the alias.",
        "別名は文字、数字、ピリオド、アンダースコア、ハイフンで 1～64 文字にしてください。",
    ),
    "站点配置含未知字段，请勿填写账号或密码。": (
        "站台設定包含未知欄位，請勿加入帳號或密碼。",
        "Unknown site fields. Omit credentials from the site definition.",
        "不明な設定項目があります。サイト定義に認証情報を含めないでください。",
    ),
    "站点协议或文件名编码不受支持。": ("不支援此通訊協定或檔名編碼。", "Unsupported protocol or filename encoding.", "非対応のプロトコルまたは文字コードです。"),
    "请填写主机名或 IP 地址，不含协议、端口和路径。": (
        "請輸入主機名稱或 IP 位址，不含通訊協定、連接埠和路徑。",
        "Enter a hostname or IP address without a protocol, port or path.",
        "ホスト名または IP のみを入力してください。プロトコル、ポート、パスは除きます。",
    ),
    "IP 地址格式无效，请将端口单独填写。": ("IP 位址無效，請另填連接埠。", "Invalid IP address. Enter the port separately.", "IP アドレスが無効です。ポートは別に入力してください。"),
    "端口应为 1 至 65535 之间的整数。": ("連接埠須為 1 到 65535 的整數。", "Enter a port number from 1 to 65535.", "ポート番号は 1～65535 の整数にしてください。"),
    "FTPS 证书指纹应为 64 位十六进制 SHA-256 值，可包含冒号和空格。": (
        "FTPS 憑證指紋應為 64 位十六進位 SHA-256 值，可包含冒號和空格。",
        "Use a 64-digit hexadecimal SHA-256 fingerprint. Spaces and colons are allowed.",
        "SHA-256 指紋は 16 進数 64 桁です。空白とコロンも使用できます。",
    ),
    "FTP 站点配置无效，请管理员检查 storage/ftp_sites.json。": (
        "FTP 站台設定無效，請管理員檢查 storage/ftp_sites.json。",
        "Invalid FTP configuration. Ask an administrator to check storage/ftp_sites.json.",
        "FTP 設定が無効です。管理者に storage/ftp_sites.json の確認を依頼してください。",
    ),
    "请填写有效的 FTP 用户名和密码。": ("請輸入有效的 FTP 使用者名稱和密碼。", "Enter a valid FTP username and password.", "有効な FTP ユーザー名とパスワードを入力してください。"),
    "请管理员按 requirements.txt 安装证书校验依赖。": (
        "請管理員依 requirements.txt 安裝憑證驗證套件。",
        "Ask an administrator to install the certificate verification dependencies from requirements.txt.",
        "管理者に requirements.txt の証明書検証ライブラリのインストールを依頼してください。",
    ),
    "FTPS 证书或加密连接验证失败，请管理员核对证书、指纹和协议。": (
        "FTPS 憑證或加密連線驗證失敗，請管理員核對憑證、指紋和通訊協定。",
        "FTPS verification failed. Ask an administrator to check the certificate, fingerprint and protocol.",
        "FTPS の検証に失敗しました。管理者に証明書、指紋、プロトコルの確認を依頼してください。",
    ),
    "无法解析目录或文件信息，请核对站点编码和 MLSD 支持。": (
        "無法解析目錄或檔案資訊，請確認編碼及 MLSD 支援。",
        "Cannot parse file information. Check the site encoding and MLSD support.",
        "一覧を解析できません。文字コードと MLSD 対応状況を確認してください。",
    ),
    "FTP 登录失败，请检查账号和密码。": (
        "FTP 登入失敗，請檢查帳號和密碼。",
        "FTP sign-in failed. Check your username and password.",
        "FTP ログインに失敗しました。ユーザー名とパスワードを確認してください。",
    ),
    "FTP 拒绝访问，请检查路径和账号的列举、下载权限。": (
        "FTP 拒絕存取。請檢查路徑和列出、下載檔案的權限。",
        "Access denied. Check the path and your listing and download permissions.",
        "アクセスが拒否されました。パスと一覧表示、ダウンロードの権限を確認してください。",
    ),
    "FTP 连接或传输中断，请核对站点、网络和被动端口后重试。": (
        "FTP 連線或傳輸中斷。請檢查站台、網路和被動模式連接埠後重試。",
        "FTP connection or transfer interrupted. Check the site, network and passive ports, then retry.",
        "FTP 接続または転送が中断されました。サイト、ネットワーク、パッシブポートを確認して再試行してください。",
    ),
    "单层目录超过一万项或响应超时，请联系管理员缩小范围。": (
        "單層目錄超過一萬項或回應逾時，請管理員縮小範圍。",
        "The folder exceeded 10,000 entries or timed out. Ask for a smaller folder.",
        "項目が 1 万件を超えたかタイムアウトしました。対象を絞ってください。",
    ),
    "目录不存在或不可访问，请刷新后重试。": (
        "目錄不存在或無法存取，請重新整理後再試。",
        "Folder missing or inaccessible. Refresh and retry.",
        "フォルダーが存在しないかアクセスできません。更新して再試行してください。",
    ),
    "每次请选择 1 至 20 个不同文件。": ("每次請選擇 1 到 20 個不同檔案。", "Select 1–20 distinct files.", "異なるファイルを 1～20 件選択してください。"),
    "选区包含不支持的文件名或格式。": ("選取項目包含不支援的檔名或格式。", "Unsupported filename or format in selection.", "選択に非対応のファイル名または形式が含まれています。"),
    "请勿重复选择同一路径。": ("請勿重複選擇同一路徑。", "Select each path only once.", "同じパスを重複して選択できません。"),
    "本批文件超过 200 MB，请分批导入。": (
        "本批檔案超過 200 MB，請分批匯入。",
        "This batch exceeds 200 MB. Split it into smaller batches.",
        "合計が 200 MB を超えました。分けて取り込んでください。",
    ),
    "所选文件已变化或已被移动，请刷新目录后重选。": (
        "所選檔案已變更或移動，請重新整理目錄後再選。",
        "A selected file changed or moved. Refresh and select again.",
        "ファイルが変更または移動されました。更新して選び直してください。",
    ),
    "传输超过 200 MB 或 5 分钟，请分批导入。": (
        "傳輸超過 200 MB 或 5 分鐘，請分批匯入。",
        "Transfer exceeded 200 MB or 5 minutes. Use smaller batches.",
        "転送が 200 MB または 5 分を超えました。分けて取り込んでください。",
    ),
    "文件为空或传输长度不符，请刷新目录后重试。": (
        "檔案為空或傳輸長度不符，請重新整理後再試。",
        "Empty file or incomplete transfer. Refresh and retry.",
        "空のファイルか転送サイズが一致しません。更新して再試行してください。",
    ),
    "所选文件包含知识库自动生成的目录说明，请取消勾选。": (
        "請取消選取知識庫自動產生的目錄說明檔。",
        "Deselect the auto-generated knowledge base folder description.",
        "自動生成されたフォルダー説明ファイルの選択を解除してください。",
    ),
    "下载期间文件信息发生变化，请刷新后重试。": (
        "下載時檔案資訊有變，請重新整理後再試。",
        "File details changed during download. Refresh and retry.",
        "ダウンロード中にファイル情報が変わりました。更新して再試行してください。",
    ),
    "每批最多选择 20 个文件。": ("每批最多選取 20 個檔案。", "Select up to 20 files per batch.", "一度に選べるのは 20 件までです。"),
    "文件选择无效，请重新选择。": ("檔案選取無效，請重新選擇。", "Invalid selection. Select again.", "選択が無効です。選び直してください。"),
    "文件不在当前可选范围内，请刷新后重选。": (
        "檔案不在可選範圍內，請重新整理後再選。",
        "File unavailable for selection. Refresh and select again.",
        "対象外のファイルです。更新して選び直してください。",
    ),
    "选择的文件超过 200 MB，请分批导入。": ("所選檔案超過 200 MB，請分批匯入。", "Selection exceeds 200 MB. Use smaller batches.", "選択が 200 MB を超えました。分けて取り込んでください。"),
    "浏览历史已变化，请重新选择目录。": ("瀏覽記錄已變更，請重新選擇目錄。", "History changed. Select a folder again.", "履歴が変わりました。フォルダーを選び直してください。"),
    "部分文件已移动或发生变化，已取消相应勾选，请核对。": (
        "部分檔案已移動或變更，已取消選取。請核對。",
        "Changed or moved files were deselected. Review your selection.",
        "移動または変更されたファイルの選択を解除しました。ご確認ください。",
    ),
}


def ft(key, **values):
    template = TEXT[key][LANGS.index(i18n.current_language())]
    return template.format(**values) if values else template


def problem_text(message):
    if not message:
        return ""
    text = str(message)
    if text.startswith("doc_type "):
        return ft("invalid_type")
    if text.startswith("department "):
        return ft("invalid_department")
    prefix = TEXT["failed"][0]
    suffix = " " + TEXT["retest"][0]
    if text.startswith(prefix):
        return ft("failed") + problem_text(text[len(prefix):])
    if text.endswith(suffix):
        return problem_text(text[:-len(suffix)]) + " " + ft("retest")
    index = LANGS.index(i18n.current_language())
    return ERRORS[text][index - 1] if index and text in ERRORS else text


def import_result(text):
    """Translate the FTP-specific pipeline failure at display time, outside the worker."""
    suffix = TEXT["changed_content"][0]
    return text.replace(suffix, ft("changed_content")) if suffix in text else text


def explorer_labels(language):
    index = LANGS.index(language)
    result = {key[3:]: row[index] for key, row in TEXT.items() if key.startswith("ui.")}
    for key in ("cancel", "opening", "checking_files"):
        result[key] = TEXT[key][index]
    return result
