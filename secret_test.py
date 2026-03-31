import os

# This is wrong way
password = "abcd1234"
api_key = "sk-mysecretkey123456"

# This is correct way  
correct_password = os.environ.get("PASSWORD")
