(ns hongchuang.askdata.web.controllers.internal
  "AI Plane → Core 的内部通道 (目前只有达梦 JDBC 代理, 见 hongchuang.askdata.dm)。

   鉴权: 共享服务令牌 AI_PLANE_TOKEN (与 Core→AI Plane 方向同一枚) + 来源地址限制
   (默认只接受 127.0.0.1/::1; 容器化部署把 AI Plane 所在地址写进 ASKDATA_INTERNAL_PEERS)。
   开会话、执行写语句、被白名单拦截都会写审计日志 (actor 为空表示系统调用)。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.datasource :as model]
   [hongchuang.askdata.dm :as dm]
   [jsonista.core :as json]
   [ring.util.http-response :as http])
  (:import
   (java.net InetAddress)
   (java.nio.charset StandardCharsets)
   (java.security MessageDigest)))

(defn- ->json [x] (json/write-value-as-string x))

(defn- deny! [status code message]
  (throw (ex-info message {:status status :code code})))

(defn- flat ^String [^String s]
  "驱动报错常是多行文本, 压成一行才放进 JSON 的 message 里, 前端与 e2e 才看得到后半句。"
  (some-> s (str/replace #"\s+" " ") str/trim))

(defn- err [status code message]
  {:status status :body {:error {:code code :message (flat message)}}})

(defn- respond
  "把服务层抛出的错误转成 JSON: ex-info {:status :code} 按原状态返回, 驱动/网络类异常统一 502 带上驱动原文。"
  [f]
  (try
    (f)
    (catch clojure.lang.ExceptionInfo e
      (let [{:keys [status code]} (ex-data e)]
        (if status (err status code (ex-message e)) (throw e))))
    (catch Exception e
      (log/error e "达梦 JDBC 通道执行失败")
      (err 502 "dm.driver_error" (str "达梦驱动报错: " (ex-message e))))))

;; ---------------------------------------------------------------- 鉴权
(defn- expected-token ^String []
  (or (some-> (System/getenv "AI_PLANE_TOKEN") str/trim not-empty) "dev-ai-plane-token"))

(defn- equal? [^String a ^String b]
  (MessageDigest/isEqual (.getBytes a StandardCharsets/UTF_8) (.getBytes b StandardCharsets/UTF_8)))

(defn- loopback? [^String addr]
  (or (str/starts-with? addr "127.") (= addr "::1") (= addr "0:0:0:0:0:0:0:1")))

(defn- peers []
  (->> (str/split (or (System/getenv "ASKDATA_INTERNAL_PEERS") "") #"[,\s]+")
       (map str/trim) (remove str/blank?) vec))

(defn- peer-forms
  "配置项可以是 IP 或 IP 前缀, 也可以是服务名 (容器化部署里直接写 ai); 服务名解析成它当前的 IP。"
  [p]
  (try (->> (InetAddress/getAllByName (str p)) enumeration-seq (mapv #(.getHostAddress ^InetAddress %)))
       (catch Exception _ [p])))

(defn- peer-allowed? [addr]
  (let [addr (str addr)
        ps (mapcat peer-forms (peers))]
    (or (loopback? addr) (some #(or (= % addr) (str/starts-with? addr %)) ps))))

(defn- bearer [req]
  (let [h (str (or (get-in req [:headers "authorization"]) (get-in req [:headers "Authorization"]) ""))]
    (when (str/starts-with? (str/lower-case h) "bearer ") (str/trim (subs h 7)))))

(defn- guard! [req]
  (let [token (bearer req)]
    (when-not (and (string? token) (equal? token (expected-token)))
      (deny! 401 "internal.unauthorized" "内部通道需要有效的服务令牌"))
    (when-not (peer-allowed? (:remote-addr req))
      (deny! 403 "internal.peer_denied"
               (str "内部通道只接受本机调用, 来源 " (:remote-addr req)
                    " 未在 ASKDATA_INTERNAL_PEERS 中放行")))))

;; ---------------------------------------------------------------- 审计
(defn- audit! [{:keys [query-fn]} action object-id detail]
  (try
    (query-fn :audit! {:tenant_id model/tenant-id :actor_id nil :action action
                       :object_type "dm_gateway" :object_id (some-> object-id str)
                       :detail (->json (dissoc detail :params)) :trace_id nil})
    (catch Exception e (log/warn "内部通道审计写入失败:" (ex-message e)))))

(defn- body [req] (get-in req [:parameters :body]))

;; ---------------------------------------------------------------- 端点
(defn open [deps req]
  (respond
    (fn []
      (guard! req)
      (let [b (body req)
            detail (dm/audit-detail b)]
        (when-not (= "dameng" (or (:target b) "dameng"))
          (deny! 422 "dm.unsupported_target" "内部 JDBC 通道当前只服务达梦"))
        (audit! deps "dm.open" (:code b) (assoc detail :writable (boolean (:writable b))))
        (try
          (http/ok (dm/open! deps model/tenant-id b))
          (catch clojure.lang.ExceptionInfo e
            (when (= 500 (:status (ex-data e)))
              (audit! deps "dm.open.failed" (:code b) (assoc detail :error (ex-message e))))
            (throw e)))))))

(defn query [deps req]
  (respond
    (fn []
      (guard! req)
      (let [{:keys [handle sql] :as b} (body req)]
        (try
          (http/ok (dm/query! handle b))
          (catch clojure.lang.ExceptionInfo e
            (when (= 422 (:status (ex-data e)))
              (audit! deps "dm.query.denied" handle {:sql sql :code (:code (ex-data e))}))
            (throw e)))))))

(defn foreign-keys
  "在受保护的内部通道中读取指定表的 JDBC 外键元数据。"
  [_deps req]
  (respond
    (fn []
      (guard! req)
      (let [{:keys [handle] :as b} (body req)]
        (http/ok (dm/foreign-keys! handle b))))))

(defn execute [deps req]
  (respond
    (fn []
      (guard! req)
      (let [{:keys [handle sql] :as b} (body req)]
        (try
          (let [r (dm/execute! handle b)]
            (audit! deps "dm.execute" handle (assoc r :session_count (dm/session-count)))
            (http/ok r))
          (catch clojure.lang.ExceptionInfo e
            (audit! deps (if (= 422 (:status (ex-data e))) "dm.execute.denied" "dm.execute.failed")
                    handle {:sql sql :error (ex-message e)})
            (throw e)))))))

(defn commit [deps req]
  (respond
    (fn []
      (guard! req)
      (let [{:keys [handle]} (body req)
            r (dm/commit! handle)]
        (audit! deps "dm.commit" handle r)
        (http/ok r)))))

(defn rollback [deps req]
  (respond
    (fn []
      (guard! req)
      (http/ok (dm/rollback! (:handle (body req)))))))

(defn close [deps req]
  (respond
    (fn []
      (guard! req)
      (http/ok (dm/close! (:handle (body req)))))))
