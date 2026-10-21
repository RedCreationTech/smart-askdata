(ns hongchuang.askdata.plan.sign
  "Approved Plan 的规范化与签名 (02 §4, ADR-007)。

  为避免跨语言 JSON 规范化差异, Core 把 {plan, approved} 序列化成一个规范 JSON 字符串,
  对这个 **字符串本身** 做 HMAC-SHA256; AI Plane 先校验字符串签名, 再解析。"
  (:require
   [integrant.core :as ig]
   [jsonista.core :as json])
  (:import
   (java.security MessageDigest)
   (javax.crypto Mac)
   (javax.crypto.spec SecretKeySpec)))

(defn- sort-keys [x]
  (cond
    (map? x) (into (sorted-map) (map (fn [[k v]] [(if (keyword? k) (subs (str k) 1) (str k)) (sort-keys v)])) x)
    (sequential? x) (mapv sort-keys x)
    :else x))

(def ^:private mapper (json/object-mapper {:encode-key-fn true}))

(defn canonical-json
  "键按字典序递归排序、无多余空白的 JSON。"
  ^String [x]
  (json/write-value-as-string (sort-keys x) mapper))

(defn- hex [^bytes bs]
  (apply str (map #(format "%02x" (bit-and % 0xff)) bs)))

(defn sha256 ^String [^String s]
  (str "sha256:" (hex (.digest (MessageDigest/getInstance "SHA-256") (.getBytes s "UTF-8")))))

(defn hmac ^String [^String secret ^String s]
  (let [mac (Mac/getInstance "HmacSHA256")]
    (.init mac (SecretKeySpec. (.getBytes secret "UTF-8") "HmacSHA256"))
    (str "hmac-sha256:" (hex (.doFinal mac (.getBytes s "UTF-8"))))))

(defn plan-hash [plan]
  (sha256 (canonical-json plan)))

(defn sign
  "返回 {:payload <规范 JSON 字符串> :signature <hmac>}, 即 /internal/v1/execute 的请求体。"
  [{:keys [secret]} approved-plan]
  (let [payload (canonical-json approved-plan)]
    {:payload payload :signature (hmac secret payload)}))

(defn verify [{:keys [secret]} {:keys [payload signature]}]
  (and (string? payload) (string? signature)
       (MessageDigest/isEqual (.getBytes ^String (hmac secret payload) "UTF-8")
                              (.getBytes ^String signature "UTF-8"))))

(defmethod ig/init-key :askdata/signer [_ {:keys [secret] :as opts}]
  (when (< (count secret) 16)
    (throw (ex-info "PLAN_SIGNING_KEY 至少 16 个字符" {})))
  opts)
