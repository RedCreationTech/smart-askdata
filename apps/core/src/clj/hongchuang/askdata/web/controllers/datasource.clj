(ns hongchuang.askdata.web.controllers.datasource
  "数据源 API (05 §2.4)。登记/测试/扫描需要 datasource.manage; 浏览表结构与样例需要 model.edit。"
  (:require
   [hongchuang.askdata.datasource :as ds]
   [hongchuang.askdata.semantic.bootstrap :as bootstrap]
   [hongchuang.askdata.semantic.service :as svc]
   [hongchuang.askdata.semantic.workspace :as ws]
   [hongchuang.askdata.web.controllers.semantic :refer [guarded]]
   [ring.util.http-response :as http]))

(defn- id-param [req k] (parse-long (get-in req [:path-params k])))

(defn list-datasources [deps req]
  (guarded deps req "model.edit" (fn [_] (http/ok {:items (ds/list-all deps)}))))

(defn get-datasource [deps req]
  (guarded deps req "model.edit" (fn [_] (http/ok (ds/get-one deps (id-param req :id))))))

(defn create-datasource [deps req]
  (guarded deps req "datasource.manage"
    (fn [u] (let [d (ds/create! deps u (get-in req [:parameters :body]))]
              (http/created (str "/api/v1/datasources/" (:id d)) d)))))

(defn update-datasource [deps req]
  (guarded deps req "datasource.manage"
    (fn [u] (http/ok (ds/update! deps u (id-param req :id) (get-in req [:parameters :body]))))))

(defn delete-datasource
  "删除: 工作区 (未废弃) 或当前生效版本里仍有数据集引用时拒绝。"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "datasource.manage"
    (fn [u]
      (let [id (id-param req :id)
            code (:code (ds/get-one deps id))
            ws-refs (for [o (query-fn :list-objects {:tenant_id ds/tenant-id :kind "dataset" :q nil})
                          :when (not= "deprecated" (:status o))
                          :when (= code (:datasource (ws/->data (:definition o))))]
                      (:ref o))
            live-refs (for [d (:datasets (svc/active-snapshot deps)) :when (= code (:datasource d))] (:ref d))]
        (http/ok (ds/delete! deps u id (distinct (concat ws-refs live-refs))))))))

(defn test-connection-config [deps req]
  (guarded deps req "datasource.manage" (fn [_] (http/ok (ds/test-config deps (get-in req [:parameters :body]))))))

(defn test-datasource [deps req]
  (guarded deps req "datasource.manage" (fn [u] (http/ok (ds/test! deps u (id-param req :id))))))

(defn introspect
  "开始扫描 (后台任务) → 202 + 扫描记录; ?wait=true 时同步扫描完再返回 200。"
  [deps req]
  (guarded deps req "datasource.manage"
    (fn [u] (let [wait? (= "true" (get-in req [:query-params "wait"]))
                  s (ds/start-scan! deps u (id-param req :id) wait?)]
              (if wait? (http/ok s) (http/accepted s))))))

(defn scans [deps req]
  (guarded deps req "model.edit"
    (fn [_] (http/ok {:items (ds/scans deps (id-param req :id) (some-> (get-in req [:query-params "limit"]) parse-long))}))))

(defn scan [deps req]
  (guarded deps req "model.edit"
    (fn [_] (http/ok (ds/scan deps (id-param req :id) (id-param req :scan-id))))))

(defn tables
  "表清单; 已建模的表附带对应的数据集 ref (:dataset)。"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (let [id (id-param req :id)
            items (ds/tables deps id (get-in req [:query-params "q"]))
            modeled (bootstrap/modeled-tables (query-fn :list-objects {:tenant_id ds/tenant-id :kind "dataset" :q nil})
                                              (:code (ds/get-one deps id)))]
        (http/ok {:items (mapv #(assoc % :dataset (modeled [(:schema_name %) (:table_name %)])) items)})))))

(defn table [deps req]
  (guarded deps req "model.edit" (fn [_] (http/ok (ds/table-detail deps (id-param req :id))))))

(defn sample
  "按页读取表样例；无主键的表由数据源明确报告不可稳定翻页。"
  [deps req]
  (guarded deps req "model.edit"
    (fn [_] (http/ok (ds/sample deps (id-param req :id)
                                  (some-> (get-in req [:query-params "limit"]) parse-long)
                                  (some-> (get-in req [:query-params "offset"]) parse-long))))))

(defn profile [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ds/profile! deps u (id-param req :id))))))

(defn ddl-draft
  "建表草案 (不落库): 自然语言意图或样本 → IR 与各库 DDL。"
  [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ds/ddl-draft deps u (id-param req :id) (get-in req [:parameters :body]))))))

(defn ddl-apply
  "执行建表: 需要 datasource.manage 权限; 默认 dry-run, confirm=true 才落库。"
  [deps req]
  (guarded deps req "datasource.manage"
    (fn [u] (http/ok (ds/ddl-apply deps u (id-param req :id) (get-in req [:parameters :body]))))))

(defn parse-detect
  "格式识别 + 内置解析 (不落库)。"
  [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ds/parse-detect deps u (get-in req [:parameters :body]))))))

(defn parse-excerpt [deps req]
  (guarded deps req "model.edit"
    (fn [u]
      {:status 200
       :headers {"Content-Type" "text/plain; charset=utf-8" "Cache-Control" "private, no-store"
                 "X-Content-Type-Options" "nosniff"}
       :body (:excerpt (ds/original-excerpt deps u (id-param req :id)))})))

(defn parse-original [deps req]
  (guarded deps req "model.edit"
    (fn [u]
      (let [{:keys [file_name content]} (ds/original-file deps u (id-param req :id))
            name (clojure.string/replace (java.net.URLEncoder/encode (str file_name) "UTF-8") "+" "%20")]
        {:status 200
         :headers {"Content-Type" "application/octet-stream" "Cache-Control" "private, no-store"
                   "Content-Disposition" (str "attachment; filename*=UTF-8''" name)}
         :body (java.io.ByteArrayInputStream. ^bytes content)}))))

(defn parse-codegen
  "大模型生成解析代码并试跑 (不落库)。"
  [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ds/parse-codegen deps u (get-in req [:parameters :body]))))))

(defn parse-run
  "用给定代码重新解析 (不落库)。"
  [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ds/parse-run deps u (get-in req [:parameters :body]))))))

(defn parse-export
  "全量解析并导出 CSV/JSON。"
  [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ds/parse-export deps u (get-in req [:parameters :body]))))))

(defn parse-load
  "解析结果写入数据源: 需要 datasource.manage; create=true 才能自动建表。"
  [deps req]
  (guarded deps req "datasource.manage"
    (fn [u] (http/ok (ds/parse-load deps u (id-param req :id) (get-in req [:parameters :body]))))))
