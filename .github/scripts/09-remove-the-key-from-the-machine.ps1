if (Test-Path build/signing-key.pem) { Remove-Item build/signing-key.pem -Force }
if (Test-Path build/signing-key.pem) { throw "the signing key is still on disk" }
