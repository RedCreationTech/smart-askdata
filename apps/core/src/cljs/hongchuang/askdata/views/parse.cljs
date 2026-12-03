(ns hongchuang.askdata.views.parse
  "多模态解析页 (指标 2): 粘贴文本/上传文件 → 格式识别 → 生成并展示解析代码与执行日志 → 写入数据源。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.parse :as p]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))

(defn- read-file! [file]
  (let [fr (js/FileReader.)]
    (set! (.-onload fr)
          (fn [_]
            (let [s (str (.-result fr))
                  i (.indexOf s ",")]
              (rf/dispatch [::p/file-read (.-name file) (subs s (inc i))]))))
    (set! (.-onerror fr) (fn [_] (rf/dispatch [::p/set-error "读取文件失败"])))
    (.readAsDataURL fr file)))

(defn- pick-file [file]
  (if (> (.-size file) (* 20 1024 1024))
    (sync! [::p/set-error "文件超过 20 MB"])
    (read-file! file))
  false)

(defn- step-title [n title extra]
  (ui/el [:span [:> ui/Tag {:color "blue"} n] " " title
          (when extra [:> ui/Text {:type "secondary"} (str "  " extra)])]))

(defn- source-card [{:keys [text file detecting?]}]
  [:> ui/Card {:title (step-title 1 "输入文本或文件"
                                 "支持 CSV / JSON / JSONL / YAML / XML / 日志 / Markdown / 键值对, 以及 PDF、Word、Excel 等文档")
               :class "parse-card"}
   [:> ui/TextArea {:rows 8 :value text :class "mono" :aria-label "待解析的文本"
                    :placeholder "粘贴要解析的文本, 例如试验报告、设备日志、接口返回的一段 JSON…"
                    :onChange #(sync! [::p/set-text (.. % -target -value)])}]
   [:div.parse-source-bar
    [:> ui/Space {:wrap true}
     [:> ui/Upload {:accept ".csv,.tsv,.json,.jsonl,.log,.txt,.md,.yaml,.yml,.xml,.kv,.pdf,.docx,.xlsx,.pptx"
                    :showUploadList false :beforeUpload pick-file}
      [:> ui/Button {:icon (ui/i :upload)} (if file "换个文件" "上传文件")]]
     (when file
       [:> ui/Space {:size 4}
        [:> ui/Tag {:icon (ui/i :file)} (:name file)]
        [:> ui/Button {:type "link" :size "small" :onClick #(sync! [::p/clear-file])} "清除"]])]
    [:> ui/Button {:type "primary" :icon (ui/i :search) :loading (boolean detecting?)
                   :disabled (and (str/blank? text) (nil? file))
                   :onClick #(rf/dispatch [::p/detect])}
     "识别格式"]]])

(defn- frame-table [{:keys [columns rows row_count truncated elapsed_ms width_error_count width_errors]}]
  (r/with-let [selection (r/atom nil)
               issues-only? (r/atom false)]
    (when (seq columns)
      (let [key-index (first (keep-indexed #(when (= %2 @selection) %1) columns))
            value-at #(get % key-index)
            counts (when (some? key-index) (frequencies (map value-at rows)))
            records (mapv (fn [i row]
                            (let [v (value-at row)
                                  issue (when (some? key-index)
                                          (cond
                                            (str/blank? (str v)) "缺少键值"
                                            (> (get counts v 0) 1) "键值重复"))]
                              (assoc (into {} (map-indexed (fn [j cell]
                                                            [(str "c" j) (if (nil? cell) "∅" (str cell))]) row))
                                     :record (inc i) :issue issue)))
                          (range) rows)
            issues (filterv :issue records)
            fixed-cols (cond-> [{:title "预览记录号" :dataIndex "record" :width 110}]
                         (some? key-index) (conj {:title "核对结果" :dataIndex "issue" :width 110}))]
        [:div.parse-frame
         [:> ui/Text {:type "secondary"}
          (str "预览 " (count rows) " 行 × " (count columns) " 列"
               (when (and row_count (> row_count (count rows)))
                 (str "（已解析 " row_count (when truncated "+") " 行）"))
               (when (some? elapsed_ms) (str " · " elapsed_ms " ms")))]
         (when (pos? (or width_error_count 0))
           [:> ui/Alert {:type "error" :showIcon true
                         :title (str width_error_count " 条记录列数异常，请修正源文件后重新识别")
                         :description (str/join "；" (map (fn [{:keys [line actual expected]}]
                                                         (str "第 " line " 行起有 " actual " 列，表头 " expected " 列"))
                                                       width_errors))}])
         [:div.parse-load-bar
          [:> ui/Select {:aria-label "核对业务键" :allowClear true :placeholder "选择业务键，核对预览记录"
                         :style {:minWidth 224} :value (when (some? key-index) @selection)
                         :options (clj->js (mapv #(hash-map :label % :value %) columns))
                         :onChange (fn [v] (reset! selection v) (reset! issues-only? false))}]
          (when (some? key-index)
            [:> ui/Space
             [:> ui/Switch {:aria-label "仅看问题记录" :checked @issues-only?
                            :onChange #(reset! issues-only? %)}]
             [:span (str "仅看问题记录（" (count issues) "）")]])]
         [:> ui/Table
          {:rowKey "record" :size "small" :scroll #js {:x "max-content"}
           :pagination {:pageSize 8 :showSizeChanger false :size "small" :hideOnSinglePage true}
           :dataSource (clj->js (if (and (some? key-index) @issues-only?) issues records))
           :columns (clj->js (into fixed-cols
                                  (map-indexed (fn [i c] {:title c :dataIndex (str "c" i)
                                                          :key (str "c" i) :ellipsis true}) columns)))}]
         (when (or truncated (and row_count (> row_count (count rows))))
           [:> ui/Text {:type "warning"}
            (if truncated "解析结果超过单次上限，请拆分文件后写入或导出。"
                "键值核对仅覆盖当前预览。导出和写入时将重新解析原始输入。")])]))))

(defn- detect-card [{:keys [detect source parse file_name requires_llm document]}]
  (when detect
    [:> ui/Card {:title (step-title 2 "识别结果" (when file_name (str "· " file_name)))
                 :class "parse-card"}
     [:> ui/Descriptions
      {:size "small" :column 4 :bordered true
       :items (clj->js
               [{:key "f" :label "格式" :children (p/format-label (:format detect))}
                {:key "c" :label "置信度" :children (str (js/Math.round (* 100 (:confidence detect))) "%")}
                {:key "e" :label "编码" :children (str/upper-case (:encoding detect))}
                {:key "n" :label "文本量"
                 :children (str (:chars source) " 字"
                                (when (:bytes source)
                                  (str " / " (.toFixed (/ (:bytes source) 1024) 1) " KB")))}])}]
     [:> ui/Paragraph {:type "secondary" :class "parse-evidence"} (:evidence detect)]
     (when-let [snippet (:source_excerpt source)]
       [:details.parse-evidence
        [:summary "查看原文摘录"]
        (when (seq (:table_locations source))
          [:p (str/join "、" (:table_locations source))])
        [:pre {:style {:whiteSpace "pre-wrap" :overflowWrap "anywhere"}} snippet]
        (when (> (:chars source) 4000) [:p "此处显示前 4000 个字符，可下载完整原件。"])])
     (when document
       [:a {:href (str "/api/v1/parse/documents/" (:id document) "/original")}
        (str "下载原文件 · DOC-" (:id document))])
     (when requires_llm
       [:> ui/Alert {:type "warning" :showIcon true :class "parse-alert"
                     :title "内置规则拿不准这个格式"
                     :description "可以用下方“生成解析代码”: 大模型写出 def parse(text), 在沙箱里试跑通过后才返回。"}])
     [frame-table parse]]))

(defn- logs-view [logs elapsed_ms]
  (when (or (seq logs) (some? elapsed_ms))
    [:div.parse-logs-wrap
     [:> ui/Text {:type "secondary"} (str "沙箱执行" (when (some? elapsed_ms) (str " · " elapsed_ms " ms")))]
     (if (seq logs)
       [:pre.parse-logs (str/join "\n" logs)]
       [:> ui/Text {:type "secondary" :class "parse-evidence"} " 无输出 (print 内容会显示在这里)"])]))

(defn- code-card [{:keys [instruction codegen code generating? running? text file] :as p}]
  [:> ui/Card {:title (step-title 3 "解析代码" "生成时将样本发给已配置的模型；手动代码可直接在本地沙箱试跑")
               :class "parse-card"}
   [:> ui/Input {:value (or (:target-fields p) "") :aria-label "目标字段" :disabled (boolean generating?)
                 :style {:marginBottom 8} :placeholder "目标字段（可选），按输出顺序填写，用逗号分隔"
                 :onChange #(sync! [::p/set-target-fields (.. % -target -value)])}]
   [:div.parse-codegen-bar
    [:> ui/Input {:value instruction
                  :placeholder "可选: 说明字段含义或命名要求, 如“提取编号、最高温度、时长、结论”"
                  :onChange #(sync! [::p/set-instruction (.. % -target -value)])}]
    [:> ui/Button {:type "primary" :loading (boolean generating?)
                   :disabled (and (str/blank? text) (nil? file))
                   :onClick #(rf/dispatch [::p/codegen])}
     (if code "重新生成" "生成解析代码")]]
   (when codegen
     [:> ui/Space {:size 8 :wrap true :class "parse-codegen-meta"}
      [:> ui/Tag {:color "green"} (str "可执行 · 第 " (:attempts codegen 1) " 次尝试")]
      (when (:model codegen) [:> ui/Tag {} (:model codegen)])
      (when (:notes codegen) [:> ui/Text {:type "secondary"} (:notes codegen)])])
   (when-let [review (when (and (= code (:code codegen)) (nil? (:run p))) (:review codegen))]
     [:> ui/Alert {:type (if (= "unavailable" (:status review)) "warning" "info")
                   :showIcon true :class "parse-alert"
                   :title (if (= "unavailable" (:status review)) "自动复核暂不可用" "模型已复核解析预览")
                   :description "生成和复核会将样本发送至已配置的模型服务；复核仅作辅助，请对照原文确认字段边界、缺失值和记录数量后再写入。"}])
   [:> ui/TextArea {:rows (if (seq code) 12 3) :value (or code "") :class "mono parse-code"
                    :aria-label "解析代码" :disabled (boolean (or running? generating? (:loading? p))) :placeholder "可在此粘贴或修改 def parse(text) 解析函数"
                    :onChange #(sync! [::p/set-code (.. % -target -value)])}]
   [:> ui/Button {:icon (ui/i :play) :loading (boolean running?) :disabled (str/blank? code)
                  :onClick #(rf/dispatch [::p/run])}
    "用这段代码试跑"]
   (when (and codegen (nil? (:run p)) (= code (:code codegen)) (seq (:source_evidence codegen)))
     [:details.parse-evidence
      [:summary "查看预览字段原文定位"]
      [:p "只展示前 20 行中最多 40 个字段的字面匹配；重复、缺失或转换后的值需人工核对，位置按提取文本的 Unicode 码位计算。"]
      [:ul (for [{:keys [row column status start end]} (take 40 (:source_evidence codegen))]
             ^{:key (str row "-" column)}
             [:li (str "第 " (inc row) " 行 · " column "："
                       (case status
                         "matched" (str "原文第 " (inc start) "–" end " 个字符")
                         "ambiguous" "原文有多处匹配"
                         "not_literal" "未找到字面匹配"
                         "missing_value" "值为空"
                         "需核对"))])]])
   (when codegen
     [logs-view (get-in codegen [:preview :logs]) (get-in codegen [:preview :elapsed_ms])])
   (when-let [frame (or (:run p) (:preview codegen))]
     [frame-table frame])])

(defn- load-card [{:keys [load-result loading? exporting?] :as p} datasources manage?]
  (let [{:keys [datasource-id schema table create]} (:load p)
        frame @(rf/subscribe [::p/frame])
        options (for [d datasources
                      :when (= "active" (:status d))]
                  {:value (:id d) :label (str (:name d) " · " (s/type-label (:type d)))})
        blocked? (or (pos? (:width_error_count frame 0)) (:truncated frame))
        n (count (:rows frame))]
    [:> ui/Card {:title (step-title 4 "写入数据源" (when (pos? n) (str "· 预览 " n " 行")))
                 :class "parse-card"}
     (when (pos? n)
       [:div.parse-load-bar
        [:> ui/Text {:type "secondary"}
         (str "页面预览 " n " 行；导出和写入都会在后端重新全量解析原始输入。")]
        [:> ui/Space
         [:> ui/Button {:icon (ui/i :download) :loading (= "csv" exporting?) :disabled blocked?
                        :onClick #(rf/dispatch [::p/export "csv"])} "导出全量 CSV"]
         [:> ui/Button {:icon (ui/i :download) :loading (= "json" exporting?) :disabled blocked?
                        :onClick #(rf/dispatch [::p/export "json"])} "导出全量 JSON"]]])
     (when-not manage?
       [:> ui/Alert {:type "info" :showIcon true :class "parse-alert"
                     :title "写入数据源需要管理员权限"
                     :description "格式识别与生成代码不受影响; 请联系管理员执行写入, 或改用管理员账号登录。"}])
     (when manage?
      [:<>
     [:div.parse-fields
      [:div.parse-field
       [:> ui/Text {:type "secondary"} "数据源"]
       [:> ui/Select {:value datasource-id :showSearch true :optionFilterProp "label" :aria-label "写入目标数据源" :options (clj->js options) :style {:width "100%"}
                      :placeholder "选择已启用的数据源"
                      :onChange #(sync! [::p/load-edit :datasource-id %])}]]
      [:div.parse-field
       [:> ui/Text {:type "secondary"} "Schema (可空)"]
       [:> ui/Input {:value schema :placeholder "public"
                     :onChange #(sync! [::p/load-edit :schema (.. % -target -value)])}]]
      [:div.parse-field
       [:> ui/Text {:type "secondary"} "目标表"]
       [:> ui/Input {:value table :placeholder "如 trial_report_parsed"
                     :onChange #(sync! [::p/load-edit :table (.. % -target -value)])}]]]
     [:div.parse-load-bar
      [:> ui/Space {:size 8}
       [:> ui/Switch {:checked (boolean create) :onChange #(sync! [::p/load-edit :create %])}]
       [:> ui/Text {:type "secondary"} "表不存在时按解析结果自动建表"]]
      [:> ui/Button {:type "primary" :icon (ui/i :save) :loading (boolean loading?)
                     :disabled (or blocked? (zero? n)) :onClick #(rf/dispatch [::p/load])}
       "写入数据源"]]
     (when load-result
       [:> ui/Alert {:type "success" :showIcon true :class "parse-alert"
                     :title (str "已写入 " (:inserted load-result) " 行 → "
                                 (:schema load-result) "." (:table load-result))
                     :description (ui/el [:div
                                          (when-let [ms (:client_elapsed_ms load-result)]
                                            (when (pos? ms)
                                              [:div.import-timing
                                               (str "提交至写入响应 " (.toFixed (/ ms 1000) 3) " 秒 · 本批折算 "
                                                    (.toLocaleString (js/Math.round (/ (* 60000 (:inserted load-result)) ms)) "zh-CN")
                                                    " 条/分钟")]))
                                          (when-some [total (:total_rows load-result)] [:div (str "表内现有 " total " 行")])
                                          (when (not= (:columns frame) (:columns load-result))
                                            [:div (str "写入字段："
                                                       (str/join "、" (map #(str %1 " → " %2)
                                                                          (:columns frame) (:columns load-result))))])
                                          (when-let [g (:governance load-result)]
                                            [:div (if (:ok g)
                                                    (str "已自动刷新元数据并完成全量画像："
                                                         (get-in g [:profile :row_count] 0) " 行 / "
                                                         (get-in g [:profile :column_count] 0) " 列")
                                                    (:warning g))])
                                          (when (:document load-result)
                                            [:a {:href "#/assets"} "在资产目录查看原文件与写入记录"])
                                          (when-let [warning (:archive_warning load-result)] [:p warning])
                                          [:pre.parse-sql (:sql load-result)]])}])])]))

(defn page []
  (let [{:keys [error] :as p} @(rf/subscribe [::p/state])
        datasources (:items @(rf/subscribe [::s/sources]))]
    [:div.page
     [:div.page-head
      [:h2.page-title "多模态解析"]
      [:> ui/Text {:type "secondary"} "文本与文档 → 结构化表, 代码可核对、可修改"]]
     (when error
       [:> ui/Alert {:type "error" :showIcon true :class "page-alert" :title error
                     :closable true :onClose #(rf/dispatch [::p/set-error nil])}])
     [source-card p]
     (when (:detect p) [detect-card (:detect p)])
     [code-card p]
     [load-card p datasources @(rf/subscribe [::subs/can? "datasource.manage"])]]))
