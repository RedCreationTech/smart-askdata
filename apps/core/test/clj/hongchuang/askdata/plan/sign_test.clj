(ns hongchuang.askdata.plan.sign-test
  (:require
   [clojure.test :refer [deftest is]]
   [hongchuang.askdata.plan.sign :as sign]))

(def signer {:secret "test-secret-0123456789"})

(deftest canonical-json-sorts-keys-recursively
  (is (= "{\"a\":1,\"b\":{\"x\":[{\"m\":\"值\",\"n\":null}],\"y\":0.9}}"
         (sign/canonical-json {:b {:y 0.9 :x [{:n nil :m "值"}]} :a 1}))))

(deftest sign-and-verify
  (let [signed (sign/sign signer {:plan {:intent "metric_query"} :approved {:run_id "r1"}})]
    (is (sign/verify signer signed))
    (is (not (sign/verify signer (update signed :payload #(.replace ^String % "r1" "r2")))))
    (is (not (sign/verify {:secret "another-secret-0123456"} signed)))))

(deftest python-compatible-hmac
  ;; 与 Python: hmac.new(b"test-secret-0123456789", b"{}", hashlib.sha256).hexdigest() 一致
  (is (= "hmac-sha256:7d01d2a4c90096f74f0604fd88c1749f4a7ac83ee7d1aff317c3b5350a2c1b43"
         (sign/hmac "test-secret-0123456789" "{}"))))
