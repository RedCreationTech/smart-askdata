(ns hongchuang.askdata.web.middleware.auth
  (:require
   [buddy.auth.backends.session :as session]
   [buddy.auth :as auth]
   [buddy.auth.accessrules :as accessrules]
   [buddy.auth.middleware :as auth-middleware]
   [clojure.string :as str])
  (:import
   [java.nio.charset StandardCharsets]
   [java.security MessageDigest]
   [javax.crypto Mac]
   [javax.crypto.spec SecretKeySpec]))

(defn on-error [request _response]
  {:status 403
   :headers {}
   :body (str "Access to " (:uri request) " is not authorized")})

(defn wrap-restricted [handler]
  (accessrules/restrict handler {:handler auth/authenticated?
                                 :on-error on-error}))

(defn wrap-auth [handler]
  (let [backend (session/session-backend)]
    (-> handler
        (auth-middleware/wrap-authentication backend)
        (auth-middleware/wrap-authorization backend))))

(defn- hmac-sha256-hex [^String secret ^String payload]
  (let [mac (Mac/getInstance "HmacSHA256")
        key-spec (SecretKeySpec. (.getBytes secret StandardCharsets/UTF_8) "HmacSHA256")]
    (.init mac key-spec)
    (apply str (map #(format "%02x" (bit-and % 0xff))
                    (.doFinal mac (.getBytes payload StandardCharsets/UTF_8))))))

(defn- valid-sig? [^String expected ^String actual]
  (and (string? actual)
       (MessageDigest/isEqual
        (.getBytes expected StandardCharsets/UTF_8)
        (.getBytes actual StandardCharsets/UTF_8))))

(defn- candidate-usernames [email role explicit-user]
  (let [email-low (some-> email str/lower-case str/trim)
        local-part (when (and email-low (str/includes? email-low "@"))
                     (first (str/split email-low #"@" 2)))
        role-up (some-> role str/upper-case str/trim)
        mapped (cond
                 (= email-low "wangfang@hongchuang.local") "qa_wang"
                 (= email-low "lizhaoyu@hongchuang.local") "zhangwei"
                 (= role-up "ADMIN") "admin"
                 :else "qa_wang")]
    (distinct (remove str/blank? [explicit-user local-part mapped]))))

(defn wrap-hc-sso
  "Verify HMAC-signed SSO headers from 红创AI工作台 (hc-ai-studio) when HC_SSO_SECRET is set.
   Populates [:session :identity {:id user-id}] so all Core controllers enforce that user's
   native roles, row-level policies, and column masking."
  [{:keys [query-fn]}]
  (fn [handler]
    (fn [req]
      (let [secret (System/getenv "HC_SSO_SECRET")
            headers (:headers req)
            email (get headers "x-hc-sso-email")
            role (or (get headers "x-hc-sso-role") "USER")
            explicit-user (or (get headers "x-hc-sso-username") "")
            ts-str (get headers "x-hc-sso-ts")
            sig (get headers "x-hc-sso-sig")]
        (if (and query-fn
                 (not (str/blank? secret))
                 (not (str/blank? email))
                 (not (str/blank? ts-str))
                 (not (str/blank? sig))
                 (nil? (get-in req [:session :identity :id])))
          (let [ts (try (Long/parseLong ts-str) (catch Exception _ nil))
                now (quot (System/currentTimeMillis) 1000)
                payload (str email "|" role "|" explicit-user "|" ts-str)
                expected (hmac-sha256-hex secret payload)]
            (if (and ts (<= (Math/abs (- now ts)) 300) (valid-sig? expected sig))
              (if-let [u (some #(let [found (query-fn :get-user-by-username {:tenant_id 1 :username %})]
                                  (when (and found (= "active" (:status found))) found))
                               (candidate-usernames email role explicit-user))]
                (handler (assoc-in req [:session :identity] {:id (:id u)}))
                (handler req))
              (handler req)))
          (handler req))))))
