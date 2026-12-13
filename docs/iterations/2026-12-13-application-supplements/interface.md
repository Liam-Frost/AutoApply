# 补件接口与恢复约定

## 读取

- GET `/api/applications/{aid}/supplements` 返回 revision、items、questions、history、phase、events、channel、target、locked、closed 和 posting_changed。每份申请只有一条 SupplementSheet，JSON 保存要求、版本选择与操作事件。revision 同时核对岗位版本、清单修订号与草案快照。
- GET `/api/documents/{did}/supplements` 列出可使用当前版本的待补项，优先显示名称或类型匹配的要求。选用由申请人逐项确认。
- empty 代表尚无活动清单，waiting 代表可继续补充，queued 代表已交接。若任务失去活动状态，读取时派生 check。prepared 代表已核对或已写入邮件草稿，仍需按既有流程批准。退回将旧清单转为 returned，保留历史，重开后清空旧选择。岗位变更须修正要求后才能继续。

## 写入

- POST `/api/applications/{aid}/supplements` 携带 request_id、expected_revision 和 action。add 或 convert 添加手动要求或转换 question。其余单项操作按 item 定位，correct 更正要求，choose 选 version_id，skip 确认不适用，link 只收 HTTPS，clear 取消选择。generate 限 40 条事实、20 份 PDF 和 24000 字符的正文，须 confirmed。生成和上传按 other 登记，默认限本申请。desk 队列本地使用无头 Chromium 与 Letter 纸张，作品集按文件名列目录。
- POST `/api/applications/{aid}/supplements/upload` 为 multipart，传入相同版本字段、item、file 和 library。仅支持 PDF 或 DOCX，最大 64 MiB，并遵守单项限制。
- continue 接受当前材料方案 input_id。校验未回答问题、文件来源和授权，创建仅准备任务。相同请求重放返回当前清单。写入成功均返回最新读取结果。版本冲突须刷新。
- 原选件工具引导定位具体附件槽。签发件和不明要求不开放自由撰写。补件期间保留问答编辑，暂停批准和重新作答。已上传文件只有在网站提供稳定标识并能核对原版本时才可跨窗口恢复，否则保留待核对，禁用重复覆盖。
