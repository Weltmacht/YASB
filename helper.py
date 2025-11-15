def get_env_data_as_dict(path: str) -> dict:
    try:
        with open(path, 'r') as f:
            return dict(tuple(line.replace('\n', '').strip().split('=')) for line
                in f.readlines() if not line.startswith('#') if not line == '\n')
    except: 
        print("You need to include the .env file")

def str_to_bool(s):
    return s.strip().lower() == 'true'