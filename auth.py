"""Локальные учетные записи: пароль не хранится в открытом виде."""
import argparse, base64, binascii, getpass, hashlib, hmac, json, os, secrets
from pathlib import Path
ITERATIONS = 600_000

def digest(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, ITERATIONS)

def record(actor, password):
    if actor < 0 or len(password) < 12:
        raise ValueError('Нужны неотрицательный ID и пароль не короче 12 символов.')
    salt = secrets.token_bytes(16)
    return {'actor': actor, 'salt': salt.hex(), 'hash': digest(password,salt).hex()}

def verify(header, accounts):
    try:
        scheme, encoded = header.split(' ', 1)
        if scheme.lower() != 'basic': return None
        login, password = base64.b64decode(encoded, validate=True).decode('utf-8').split(':',1)
        item = accounts.get(login)
        salt = bytes.fromhex(item['salt']) if item else bytes(16)
        expected = bytes.fromhex(item['hash']) if item else bytes(32)
        match = hmac.compare_digest(digest(password,salt),expected)
        return item['actor'] if item and match else None
    except (ValueError, KeyError, TypeError, binascii.Error, UnicodeError):
        return None

def main():
    p=argparse.ArgumentParser(description='Добавление или обновление локальной учетной записи')
    p.add_argument('file',type=Path); p.add_argument('login'); p.add_argument('actor',type=int)
    a=p.parse_args()
    if not a.login or ':' in a.login: p.error('Некорректный логин')
    password=getpass.getpass('Пароль: ')
    if password != getpass.getpass('Повторите пароль: '): p.error('Пароли различаются')
    accounts=json.loads(a.file.read_text('utf-8')) if a.file.exists() else {}
    accounts[a.login]=record(a.actor,password)
    tmp=a.file.with_suffix(a.file.suffix+'.tmp')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump(accounts,f,ensure_ascii=False,indent=2)
    tmp.replace(a.file)
    print('Учетная запись сохранена. Перезапустите сервер.')

if __name__=='__main__': main()
