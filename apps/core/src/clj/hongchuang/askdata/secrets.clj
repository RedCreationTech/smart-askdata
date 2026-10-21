(ns hongchuang.askdata.secrets
  "数据源密码加密 (04 §3): AES-256-GCM, 主密钥来自 ASKDATA_MASTER_KEY (32 字节 base64)。
  密文格式 nonce(12) || ciphertext || tag(16); 附加数据 \"datasource:<tenant_id>:<code>\" 把密文绑定到记录,
  与 AI Plane askdata/datasource.py 的 decrypt_secret 对应 (契约样例见 contracts/secrets/)。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [integrant.core :as ig])
  (:import
   (java.security MessageDigest SecureRandom)
   (java.util Arrays Base64)
   (javax.crypto Cipher)
   (javax.crypto.spec GCMParameterSpec SecretKeySpec)))

(def dev-phrase "dev-askdata-master-key-change-me")

(defn- sha256 ^bytes [^String s]
  (.digest (MessageDigest/getInstance "SHA-256") (.getBytes s "UTF-8")))

(defn master-key
  "base64 主密钥 → 32 字节; 为空时用开发密钥并告警 (生产必须配置)。"
  ^bytes [s]
  (if (str/blank? s)
    (do (log/warn "未配置 ASKDATA_MASTER_KEY, 使用开发密钥加密数据源密码 (生产环境必须配置)")
        (sha256 dev-phrase))
    (let [k (.decode (Base64/getDecoder) (str/trim s))]
      (when-not (= 32 (alength k))
        (throw (ex-info "ASKDATA_MASTER_KEY 必须是 32 字节的 base64" {})))
      k)))

(defn aad ^bytes [tenant-id code] (.getBytes (str "datasource:" tenant-id ":" code) "UTF-8"))

(defn encrypt
  ^bytes [^bytes key ^String plaintext ^bytes aad]
  (let [nonce (byte-array 12)
        _ (.nextBytes (SecureRandom.) nonce)
        c (doto (Cipher/getInstance "AES/GCM/NoPadding")
            (.init Cipher/ENCRYPT_MODE (SecretKeySpec. key "AES") (GCMParameterSpec. 128 nonce))
            (.updateAAD aad))
        ct (.doFinal c (.getBytes plaintext "UTF-8"))
        out (byte-array (+ 12 (alength ct)))]
    (System/arraycopy nonce 0 out 0 12)
    (System/arraycopy ct 0 out 12 (alength ct))
    out))

(defn decrypt
  ^String [^bytes key ^bytes blob ^bytes aad]
  (let [c (doto (Cipher/getInstance "AES/GCM/NoPadding")
            (.init Cipher/DECRYPT_MODE (SecretKeySpec. key "AES") (GCMParameterSpec. 128 (Arrays/copyOfRange blob 0 12)))
            (.updateAAD aad))]
    (String. (.doFinal c (Arrays/copyOfRange blob 12 (alength blob))) "UTF-8")))

(defmethod ig/init-key :askdata/secrets [_ {:keys [master-key-b64]}]
  {:key (master-key master-key-b64)})
