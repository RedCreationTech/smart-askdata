(ns hongchuang.askdata.secrets-test
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.secrets :as s])
  (:import (java.util Base64)))

(def contract (fx/read-json "contracts/secrets/datasource_secret.json"))
(defn- b64 [x] (.decode (Base64/getDecoder) ^String x))

(deftest decrypts-ciphertext-made-by-ai-plane
  (is (= (:plaintext contract)
         (s/decrypt (s/master-key "") (b64 (:by_ai_plane contract)) (s/aad (:tenant_id contract) (:code contract))))))

(deftest roundtrip-and-aad-binding
  (let [k (s/master-key "")
        blob (s/encrypt k "s3cret" (s/aad 1 "erp"))]
    (is (= "s3cret" (s/decrypt k blob (s/aad 1 "erp"))))
    (testing "密文不能挪到别的数据源记录上用"
      (is (thrown? javax.crypto.AEADBadTagException (s/decrypt k blob (s/aad 1 "mes")))))
    (testing "每次加密的 nonce 不同"
      (is (not= (seq blob) (seq (s/encrypt k "s3cret" (s/aad 1 "erp"))))))))

(deftest master-key-validation
  (is (= 32 (alength (s/master-key (.encodeToString (java.util.Base64/getEncoder) (byte-array 32))))))
  (is (thrown-with-msg? clojure.lang.ExceptionInfo #"32 字节" (s/master-key "c2hvcnQ="))))
